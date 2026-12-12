"""End-to-end API tests (jobs run inline via sync mode)."""
import pytest

MIME = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".tiff": "image/tiff",
        ".xlsx": "application/octet-stream", ".xls": "application/octet-stream", ".csv": "text/csv",
        ".exe": "application/octet-stream"}


def upload(client, *paths):
    files = [("files", (p.name, p.read_bytes(), MIME.get(p.suffix, "application/octet-stream"))) for p in paths]
    r = client.post("/api/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()


@pytest.fixture(scope="module")
def processed(client, fixtures):
    keys = ["digital_pdf", "batch_pdf", "scanned_pdf", "png", "jpg", "tiff", "xlsx", "xls", "csv"]
    body = upload(client, *[fixtures[k][0] for k in keys])
    assert not body["rejected"]
    return {k: d for k, d in zip(keys, body["accepted"])}


def test_auth_required(client):
    r = client.get("/api/documents", headers={"X-API-Key": "wrong"})
    assert r.status_code == 401


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["auth_enabled"] is True


def test_all_types_processed(client, processed, fixtures):
    for key, doc in processed.items():
        st = client.get(f"/api/documents/{doc['id']}/status").json()
        assert st["status"] in ("completed", "needs_review"), (key, st)
        assert st["progress"] == 100
        results = client.get(f"/api/documents/{doc['id']}/results").json()
        truth = fixtures[key][1]
        truth = truth if isinstance(truth, list) else [truth]
        assert len(results) == len(truth), key
        got = {r["invoice_number"] for r in results}
        for t in truth:
            assert t.invoice_number in got, (key, t.invoice_number, got)


def test_document_detail_pages_history(client, processed):
    doc_id = processed["batch_pdf"]["id"]
    d = client.get(f"/api/documents/{doc_id}").json()
    assert d["invoice_count"] == 3 and d["page_count"] >= 3
    assert all(inv["page_start"] for inv in d["invoices"])
    pages = client.get(f"/api/documents/{doc_id}/pages").json()
    assert pages["total"] == d["page_count"] and pages["items"][0]["method"] == "digital"
    hist = [e["event_type"] for e in client.get(f"/api/documents/{doc_id}/history").json()]
    assert hist[:3] == ["uploaded", "queued", "started"] and "completed" in hist and "segmented" in hist
    jobs = client.get(f"/api/documents/{doc_id}/jobs").json()
    assert jobs[0]["status"] == "succeeded"


def test_list_and_filter_documents(client, processed):
    r = client.get("/api/documents", params={"file_type": "xlsx"}).json()
    assert r["total"] >= 1 and all(d["file_type"] == "xlsx" for d in r["items"])


def test_rejects_invalid_uploads(client, fixtures):
    c = fixtures["corrupt"]
    body = upload(client, c["evil.exe"], c["pdf_as_png.png"], c["empty.csv"])
    assert not body["accepted"]
    reasons = " ".join(x["reason"] for x in body["rejected"])
    assert "not supported" in reasons and "does not match" in reasons and "empty" in reasons


def test_corrupted_file_fails_and_can_be_reprocessed(client, fixtures):
    body = upload(client, fixtures["corrupt"]["garbage.png"], fixtures["corrupt"]["fake.xlsx"])
    for d in body["accepted"]:
        st = client.get(f"/api/documents/{d['id']}/status").json()
        assert st["status"] == "failed" and st["error"]
    r = client.post("/api/jobs/reprocess-failed")
    assert r.status_code == 202
    assert set(d["id"] for d in body["accepted"]) <= set(r.json()["requeued"])
    doc_id = body["accepted"][0]["id"]
    r = client.post(f"/api/documents/{doc_id}/reprocess")
    assert r.status_code == 202
    jobs = client.get(f"/api/documents/{doc_id}/jobs").json()
    assert len(jobs) == 3 and all(j["status"] == "failed" for j in jobs)
    assert client.get("/api/jobs", params={"status": "failed"}).json()["total"] >= 3


def test_truncated_pdf_is_recovered_but_flagged(client, fixtures):
    doc = upload(client, fixtures["corrupt"]["truncated.pdf"])["accepted"][0]
    st = client.get(f"/api/documents/{doc['id']}/status").json()
    assert st["status"] == "needs_review"
    res = client.get(f"/api/documents/{doc['id']}/results").json()
    assert res and all(any(i["code"] == "source_document_damaged" for i in r["issues"]) for r in res)


def test_correction_flow(client, processed):
    doc_id = processed["digital_pdf"]["id"]
    inv = client.get(f"/api/documents/{doc_id}/results").json()[0]
    r = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"total": "1,000.00"}, "comment": "test"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1000.0 and body["review_status"] == "corrected"
    assert body["needs_review"] and any(i["code"] == "total_mismatch" for i in body["issues"])
    assert body["corrections"][0]["old_value"] == inv["total"]
    # restore the correct value -> issue disappears
    r = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"total": inv["total"]}})
    assert not any(i["code"] == "total_mismatch" for i in r.json()["issues"])
    assert len(r.json()["corrections"]) == 2
    # invalid value rejected
    r = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"total": "abc"}})
    assert r.status_code == 422
    r = client.patch(f"/api/invoices/{inv['id']}", json={"fields": {"id": "x"}})
    assert r.status_code == 422


def test_line_item_correction_and_approve(client, processed):
    doc_id = processed["png"]["id"]
    inv = client.get(f"/api/documents/{doc_id}/results").json()[0]
    items = inv["line_items"] + [{"description": "Extra", "quantity": 1, "unit_price": 5, "amount": 5}]
    r = client.patch(f"/api/invoices/{inv['id']}", json={"line_items": items})
    assert any(i["code"] == "line_items_mismatch" for i in r.json()["issues"])
    r = client.post(f"/api/invoices/{inv['id']}/approve", json={"comment": "checked"})
    assert r.json()["review_status"] == "approved" and r.json()["needs_review"] is False


def test_duplicate_invoice_detected(client, fixtures):
    body = upload(client, fixtures["digital_pdf"][0])
    doc = body["accepted"][0]
    assert doc["duplicate_of"]  # same file hash
    res = client.get(f"/api/documents/{doc['id']}/results").json()
    assert any(i["code"] == "duplicate_invoice" for i in res[0]["issues"])
    assert res[0]["needs_review"] is True


def test_invoice_list_filters_and_export(client, processed, fixtures):
    inv = fixtures["xlsx"][1][0]
    r = client.get("/api/invoices", params={"invoice_number": inv.invoice_number}).json()
    assert r["total"] >= 1 and r["items"][0]["total"] == inv.total
    r = client.get("/api/invoices", params={"min_total": inv.total, "max_total": inv.total}).json()
    assert any(i["invoice_number"] == inv.invoice_number for i in r["items"])
    r = client.get("/api/invoices", params={"needs_review": True}).json()
    assert all(i["needs_review"] for i in r["items"])
    csv_text = client.get("/api/invoices/export.csv").text
    assert csv_text.startswith("id,document_id,invoice_number") and inv.invoice_number in csv_text


def test_search_modes(client, processed, fixtures):
    inv = fixtures["batch_pdf"][1][1]
    for mode in ("keyword", "semantic", "hybrid"):
        r = client.get("/api/search", params={"q": inv.invoice_number, "mode": mode}).json()
        assert r["count"] >= 1, mode
        if mode != "semantic":
            assert r["results"][0]["invoice_number"] == inv.invoice_number, mode
    sup = fixtures["xls"][1][0].supplier_name
    r = client.get("/api/search", params={"q": "", "supplier": sup.split()[0]}).json()
    assert r["count"] >= 1 and all(sup.split()[0].lower() in (h["supplier_name"] or "").lower() for h in r["results"])
    r = client.get("/api/search", params={"q": "invoice", "file_type": "csv"}).json()
    assert all(h["file_type"] == "csv" for h in r["results"])
    assert client.get("/api/search", params={"q": "x", "mode": "bogus"}).status_code == 422


def test_reconciliation_endpoint(client, fixtures, rng):
    from evaluation import synth
    from tests.conftest import FIX

    invs = [synth.make_invoice(rng) for _ in range(3)]
    synth.write_pdf(FIX / "recon.pdf", invs, rng, template="classic")
    changed = [invs[0], synth.TruthInvoice(**{**invs[1].to_dict(), "total": invs[1].total + 10})]
    synth.write_csv(FIX / "recon.csv", synth.register_rows(changed, 0))
    a, b = upload(client, FIX / "recon.pdf", FIX / "recon.csv")["accepted"]
    r = client.post("/api/reconciliations", json={"left_document_id": a["id"], "right_document_id": b["id"]})
    assert r.status_code == 200, r.text
    s = r.json()["summary"]
    assert (s["matched"], s["mismatched"], s["missing_in_right"]) == (1, 1, 1)
    # export rows are records of the PDF invoices, not duplicates of them
    csv_res = client.get(f"/api/documents/{b['id']}/results").json()
    assert not any(i["code"] == "duplicate_invoice" for r in csv_res for i in r["issues"])
    rid = r.json()["id"]
    assert client.get(f"/api/reconciliations/{rid}").json()["summary"] == s


def test_stats_and_file_download(client, processed):
    s = client.get("/api/stats").json()
    assert s["documents"] >= 9 and s["invoices"] >= 10 and 0 <= s["failure_rate"] <= 1
    r = client.get(f"/api/documents/{processed['digital_pdf']['id']}/file")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_delete_document(client, fixtures):
    doc = upload(client, fixtures["csv"][0])["accepted"][0]
    assert client.delete(f"/api/documents/{doc['id']}").status_code == 204
    assert client.get(f"/api/documents/{doc['id']}").status_code == 404
