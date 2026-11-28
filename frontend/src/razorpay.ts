// Razorpay Checkout runs in Razorpay's own iframe; card details never touch
// our servers. We only get back a signed result to forward for verification.
interface RazorpayResult { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string }
interface RazorpayOptions {
  key: string; order_id: string; amount: number; currency: string; name: string; description: string;
  prefill?: { email?: string }; theme?: { color: string };
  handler: (result: RazorpayResult) => void;
  modal?: { ondismiss?: () => void };
}
declare global {
  interface Window { Razorpay?: new (options: RazorpayOptions) => { open: () => void; on: (event: string, cb: (r: { error: { description: string } }) => void) => void } }
}

let loading: Promise<void> | null = null;
function loadScript(): Promise<void> {
  if (window.Razorpay) return Promise.resolve();
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = "https://checkout.razorpay.com/v1/checkout.js";
    script.onload = () => resolve();
    script.onerror = () => { loading = null; reject(new Error("Couldn't load Razorpay. Check your connection.")); };
    document.body.appendChild(script);
  });
  return loading;
}

/** Opens Checkout; resolves with the signed result, or null if dismissed. */
export async function openRazorpay(options: Omit<RazorpayOptions, "handler" | "modal">): Promise<RazorpayResult | null> {
  await loadScript();
  return new Promise((resolve, reject) => {
    const rzp = new window.Razorpay!({ ...options, handler: resolve, modal: { ondismiss: () => resolve(null) } });
    rzp.on("payment.failed", (r) => reject(new Error(r.error.description)));
    rzp.open();
  });
}
