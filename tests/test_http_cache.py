"""ETags and 304 Not Modified on public reads."""


def test_unchanged_reads_return_304_and_changes_return_new_data(make_sale, client, auth):
    sale = make_sale(stock=3)
    for url in ("/api/v1/events/", f"/api/v1/events/{sale.event_id}",
                f"/api/v1/events/{sale.event_id}/ticket_types"):
        first = client.get(url)
        etag = first.headers["ETag"]
        assert first.status_code == 200 and "max-age" in first.headers["Cache-Control"]
        again = client.get(url, headers={"If-None-Match": etag})
        assert again.status_code == 304 and again.content == b""
        assert again.headers["ETag"] == etag

    url = f"/api/v1/events/{sale.event_id}/ticket_types"
    etag = client.get(url).headers["ETag"]
    from tests.test_correctness import reserve
    reserve(sale)  # stock changed: the old ETag no longer matches
    changed = client.get(url, headers={"If-None-Match": etag})
    assert changed.status_code == 200 and changed.json()[0]["remaining_tickets"] == 2
    assert changed.headers["ETag"] != etag
    assert 'http_conditional_responses_total{result="not_modified"}' in client.get("/metrics").text


def test_openapi_still_documents_the_response_shapes(client):
    schema = client.get("/openapi.json").json()
    response = schema["paths"]["/api/v1/events/{event_id}"]["get"]["responses"]["200"]
    assert "EventResponseSchema" in str(response)
