// Full user journey through the real UI against the real API:
// organizer creates an event, a buyer books and pays, the organizer checks
// them in (twice: the second scan must fail), and access rules hold.
//
//   E2E_BASE_URL   frontend URL (default http://localhost:5173)
//   PASS_CODE_CMD  prints a reservation's QR pass code; {id} is replaced.
//                  Default runs it in the dev API container.
//   E2E_SHOTS      optional directory for screenshots
import { chromium } from "playwright";
import { execSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const BASE = process.env.E2E_BASE_URL ?? "http://localhost:5173";
const PASSWORD = "tickets at the gate";
const SHOTS = process.env.E2E_SHOTS;
const VERIFY_CMD = process.env.VERIFY_CMD ??
  "docker compose exec -T api python -m scripts.verify_email {email}";
const PASS_CODE_CMD = process.env.PASS_CODE_CMD ??
  `docker compose exec -T api python -c "from src.event.services.ticket_pass import pass_code; print(pass_code('{id}'))"`;
const run = Date.now().toString(36).slice(-5);
const errors = [];
let step = 0;

const browser = await chromium.launch();

async function newPage(viewport = { width: 1280, height: 860 }) {
  const ctx = await browser.newContext({ viewport });
  const page = await ctx.newPage();
  pages.push(page);
  page.on("console", (m) => m.type() === "error" && errors.push(`console: ${m.text()}`));
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  return page;
}
async function shot(page, name) {
  step += 1;
  if (!SHOTS) return;
  await page.screenshot({ path: `${SHOTS}/${String(step).padStart(2, "0")}-${name}.png`, fullPage: true });
}
function check(cond, msg) { if (!cond) throw new Error(`FAILED: ${msg}`); console.log(`ok - ${msg}`); }

async function signup(page, role, username) {
  await page.goto(`${BASE}/signup`);
  await page.getByText(role === "ORG" ? "Host events" : "Buy tickets").click();
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Email").fill(`${username}@example.com`);
  await page.getByLabel("Password", { exact: true }).fill(PASSWORD);
  await page.getByLabel("Confirm password").fill(PASSWORD);
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByRole("button", { name: "Log out" }).waitFor();
  await page.getByText("Confirm your email").waitFor();  // unverified banner
  execSync(VERIFY_CMD.replace("{email}", `${username}@example.com`));
  await page.reload();
  await page.getByRole("button", { name: "Log out" }).waitFor();
}

const pages = [];
try {
// --- organizer creates an event and a ticket type
const org = await newPage();
await org.goto(BASE);
await shot(org, "home-logged-out");
await signup(org, "ORG", `org${run}`);
await shot(org, "signed-up-organizer");
await org.getByRole("link", { name: "Organizer" }).click();
await org.getByRole("button", { name: "+ New event" }).click();
await org.getByLabel("Event name").fill(`Jazz Night ${run}`);
await org.getByLabel("Description").fill("An evening of live jazz.\nDoors open at 6 PM.");
await org.getByLabel("Venue", { exact: true }).fill("Blue Note Hall");
await org.getByLabel("City", { exact: true }).fill("Bengaluru");
await org.getByLabel("Starts").fill("2027-04-10T19:00");
await org.getByLabel("Ends").fill("2027-04-10T23:00");
await org.getByLabel("Capacity").fill("120");
await shot(org, "create-event-form");
await org.getByRole("button", { name: "Create event" }).click();
await org.getByText("Event created").waitFor();
const eventUrl = org.url();
const eventId = eventUrl.split("/").pop();
check(eventUrl.includes("/organizer/events/"), "event created, landed on manage page");
await org.getByRole("button", { name: "Change time zone" }).click();
await org.getByLabel("Venue time zone").fill("Asia/Kolkata");
await org.getByRole("button", { name: "Save", exact: true }).click();
await org.getByText("(Asia/Kolkata)").waitFor();
check(true, "organizer set the venue time zone");
for (const [name, desc, price, qty] of [["General", "Standing", "799", "100"], ["VIP", "Front rows + drink", "2499", "20"]]) {
  await org.getByPlaceholder("Name (e.g. VIP)").fill(name);
  await org.getByPlaceholder("Description").fill(desc);
  await org.getByPlaceholder("Price ₹").fill(price);
  await org.getByPlaceholder("Quantity").fill(qty);
  await org.getByRole("button", { name: "Add", exact: true }).click();
  await org.getByRole("cell", { name, exact: true }).waitFor();
}
check(true, "two ticket types added");
// Photo upload: the real file goes through validation and re-encoding.
await org.locator('input[type="file"]').setInputFiles(fileURLToPath(new URL("../../scripts/demo_images/comedy.jpg", import.meta.url)));
await org.getByText("Change photo").waitFor();
check(await org.locator("img.photo-preview").evaluate((img) => img.complete && img.naturalWidth > 0), "event photo uploaded and shown");

// --- attendee finds the event, books 2 VIP, pays
const buyer = await newPage();
await signup(buyer, "ATT", `fan${run}`);
await buyer.goto(BASE);
await buyer.getByLabel("Search events").fill(run);
await shot(buyer, "events-search");
const card = buyer.getByRole("link", { name: new RegExp(`Jazz Night ${run}`) });
check(await card.locator("img.event-img").evaluate((img) => img.complete && img.naturalWidth > 0), "photo shown on the event card");
await card.click();
await buyer.getByText("VIP").first().click();
await buyer.getByLabel("Quantity").selectOption("2");
await shot(buyer, "event-detail-selected");
check(await buyer.getByText("₹4,998.00").isVisible(), "price shown for 2 × VIP");
await buyer.getByRole("button", { name: "Reserve tickets" }).click();
await buyer.waitForURL(/\/checkout\//);
await buyer.getByText("Seats held for").waitFor();
await shot(buyer, "checkout");
await buyer.getByRole("button", { name: /^Pay / }).click();
await buyer.waitForURL(/\/tickets$/);
await buyer.getByText("Payment successful").waitFor();
await shot(buyer, "my-tickets-paid");
// Tokens must be unreachable from page scripts: nothing in storage, and the
// refresh cookie is httpOnly (absent from document.cookie).
const exposed = await buyer.evaluate(() => JSON.stringify({ ...localStorage, ...sessionStorage }) + document.cookie);
check(!/eyJ|tf_refresh/.test(exposed), "no token readable by page scripts");
// API client login (no cookie) to look up the reservation for the scanner step.
const apiToken = (await (await fetch(`${BASE}/api/v1/auth/token`, { method: "POST",
  body: new URLSearchParams({ username: `fan${run}@example.com`, password: PASSWORD }) })).json()).access_token;
const reservationId = (await (await fetch(`${BASE}/api/v1/reservations/me`, {
  headers: { Authorization: `Bearer ${apiToken}` } })).json()).find((r) => r.status === "completed")?.id ?? "";
await buyer.reload();
check(!(await buyer.getByText("Payment successful").isVisible()), "success banner not shown again after refresh");
await buyer.getByRole("button", { name: "Show QR" }).waitFor();
check(true, "still signed in after reload (session restored from the refresh cookie)");
check(reservationId.length === 36, "payment completed and redirected to My tickets");
await buyer.getByRole("button", { name: "Show QR" }).click();
await buyer.getByAltText("Ticket QR code").waitFor();
await shot(buyer, "qr-modal");
check(await buyer.getByAltText("Ticket QR code").evaluate((img) => img.naturalWidth > 100), "QR image rendered");
await buyer.keyboard.press("Escape");

// mobile layout check
const mobile = await newPage({ width: 390, height: 844 });
await mobile.goto(`${BASE}/events/${eventId}`);
await mobile.getByText("VIP").first().waitFor();
await shot(mobile, "mobile-event-detail");
const overflow = await mobile.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
check(!overflow, "no horizontal scroll at phone width");

// --- organizer sees analytics and checks the buyer in (QR content = pass code)
const code = execSync(PASS_CODE_CMD.replace("{id}", reservationId)).toString().trim().split("\n").pop();
await org.reload();
await org.getByText("Bookings").waitFor();
await org.locator(".stat strong", { hasText: "₹4,998.00" }).waitFor();
check(true, "organizer revenue shows ₹4,998");
await org.getByPlaceholder(/TKT1/).fill(code);
await org.getByRole("button", { name: "Check in" }).click();
await org.getByText(/Admitted 2 × VIP/).waitFor();
await shot(org, "organizer-dashboard-checked-in");
await org.getByPlaceholder(/TKT1/).fill(code);
await org.getByRole("button", { name: "Check in" }).click();
await org.getByText(/Already checked in/).waitFor();
check(true, "second scan of the same pass rejected");
await org.getByRole("button", { name: "Settle payout" }).click();
await org.getByText(/Settled 1 payments/).waitFor();
check(true, "payout settled");

// --- cancellation: buyer books another ticket, pays, cancels for a refund
await buyer.goto(`${BASE}/events/${eventId}`);
await buyer.getByText("General").first().click();
await buyer.getByRole("button", { name: "Reserve tickets" }).click();
await buyer.getByRole("button", { name: /^Pay / }).click();
await buyer.waitForURL(/\/tickets$/);
// Only the unused booking offers cancellation (the VIP one was scanned in).
await buyer.getByRole("button", { name: "Cancel booking" }).click();
await buyer.getByRole("button", { name: /Cancel and refund ₹799/ }).click();
await buyer.getByText("is on its way back to you").waitFor();
// The list reloads after the banner appears, so wait for it rather than count at once.
await buyer.locator(".badge", { hasText: "Refunded" }).waitFor();
check(await buyer.locator(".badge", { hasText: "Refunded" }).count() === 1, "buyer cancelled a paid booking and was refunded");

// --- organizer cancels the event; buyers see it
await org.getByRole("button", { name: "Cancel this event" }).click();
await org.getByLabel(/Reason shown to buyers/).fill("Artist unwell");
await org.getByRole("button", { name: "Cancel event and refund everyone" }).click();
await org.getByText(/You cancelled this event \(Artist unwell\)/).waitFor();
await buyer.goto(`${BASE}/events/${eventId}`);
await buyer.getByText("The organizer cancelled this event: Artist unwell").waitFor();
check(true, "organizer cancelled the event; its page tells buyers why");

// --- account page: devices listed; signing out everywhere ends this session
await buyer.goto(`${BASE}/account`);
await buyer.getByText("This device").waitFor();
await buyer.getByRole("button", { name: "Sign out everywhere" }).click();
await buyer.getByText("signed out on every device").waitFor();
await buyer.goto(`${BASE}/tickets`);
await buyer.waitForURL(/\/login/);
check(true, "account page lists this device; sign out everywhere ends the session");
await buyer.getByLabel("Email").fill(`fan${run}@example.com`);
await buyer.getByLabel("Password", { exact: true }).fill(PASSWORD);
await buyer.getByRole("button", { name: "Sign in" }).click();
await buyer.getByRole("button", { name: "Log out" }).waitFor();

// --- buyer cannot open the organizer area; login errors are shown
await buyer.goto(`${BASE}/organizer`);
const redirected = await buyer.waitForURL((u) => new URL(u).pathname === "/", { timeout: 5000 }).then(() => true, () => false);
check(redirected, `attendee redirected away from organizer area (at ${new URL(buyer.url()).pathname})`);
const anon = await newPage();
await anon.goto(`${BASE}/login`);
await anon.getByLabel("Email").fill("nobody@example.com");
await anon.getByLabel("Password", { exact: true }).fill("wrongpass1");
await anon.getByRole("button", { name: "Sign in" }).click();
await anon.getByRole("alert").waitFor();
await shot(anon, "login-error");
check((await anon.getByRole("alert").innerText()) === "Incorrect email or password.", "bad login shows a clear message");

} catch (error) {
  // On failure, capture every open page so CI artifacts show what happened.
  const dir = SHOTS ?? ".";
  for (const [i, pg] of pages.entries()) {
    await pg.screenshot({ path: `${dir}/FAILED-page${i}.png`, fullPage: true }).catch(() => {});
    console.log(`FAILED page${i}: ${pg.url()}`);
  }
  throw error;
}
await browser.close();
const unexpected = errors.filter((e) => !/401|409|Unauthorized/.test(e));  // 409 = deliberate double scan
console.log(unexpected.length ? `BROWSER ERRORS:\n${unexpected.join("\n")}` : "no browser console errors");
process.exit(unexpected.length ? 1 : 0);
