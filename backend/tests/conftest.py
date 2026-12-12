"""Test configuration: isolated SQLite DB + storage, offline embeddings, LLM off, inline jobs."""
from __future__ import annotations

import os
import random
import shutil
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="docintel_test_"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_TMP / 'test.db').as_posix()}",
    "STORAGE_DIR": str(_TMP / "uploads"),
    "EMBEDDING_PROVIDER": "hashing",
    "LLM_MODE": "off",
    "QUEUE_BACKEND": "local",
    "API_KEYS": "test-key",
    "RATE_LIMIT_PER_MINUTE": "0",
    "OCR_WORKERS": "2",
})

from app.db import init_db  # noqa: E402
from app.tasks import set_sync_mode  # noqa: E402

from evaluation import synth  # noqa: E402

init_db()
set_sync_mode(True)

FIX = _TMP / "fixtures"
FIX.mkdir(exist_ok=True)


def pytest_sessionfinish(session, exitstatus):  # pragma: no cover
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture(scope="session")
def rng():
    return random.Random(1234)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        c.headers.update({"X-API-Key": "test-key"})
        yield c


@pytest.fixture(scope="session")
def fixtures(rng) -> dict:
    """Generate one file of every supported type (with ground truth)."""
    out: dict = {}
    inv = synth.make_invoice(rng)
    synth.write_pdf(FIX / "digital.pdf", [inv], rng, template="classic")
    out["digital_pdf"] = (FIX / "digital.pdf", inv)

    batch = [synth.make_invoice(rng) for _ in range(3)]
    synth.write_pdf(FIX / "batch.pdf", batch, rng, template="modern")
    out["batch_pdf"] = (FIX / "batch.pdf", batch)

    inv_s = synth.make_invoice(rng)
    synth.write_scanned_pdf(FIX / "scanned.pdf", [inv_s], rng, quality="clean")
    out["scanned_pdf"] = (FIX / "scanned.pdf", inv_s)

    inv_i = synth.make_invoice(rng)
    synth.render_image(inv_i, rng, "medium").save(FIX / "scan.png")
    out["png"] = (FIX / "scan.png", inv_i)

    inv_j = synth.make_invoice(rng)
    synth.render_image(inv_j, rng, "clean").save(FIX / "scan.jpg", quality=90)
    out["jpg"] = (FIX / "scan.jpg", inv_j)

    inv_t1, inv_t2 = synth.make_invoice(rng), synth.make_invoice(rng)
    f1, f2 = synth.render_image(inv_t1, rng, "clean"), synth.render_image(inv_t2, rng, "clean")
    f1.save(FIX / "multi.tiff", save_all=True, append_images=[f2])
    out["tiff"] = (FIX / "multi.tiff", [inv_t1, inv_t2])

    reg = [synth.make_invoice(rng) for _ in range(4)]
    items = [synth.make_invoice(rng) for _ in range(2)]
    synth.write_xlsx(FIX / "register.xlsx", {"Invoices": synth.register_rows(reg, 0),
                                              "Items": synth.line_item_rows(items)})
    out["xlsx"] = (FIX / "register.xlsx", reg + items)

    xls = [synth.make_invoice(rng) for _ in range(3)]
    synth.write_xls(FIX / "register.xls", {"Sheet1": synth.register_rows(xls, 1)})
    out["xls"] = (FIX / "register.xls", xls)

    csv_inv = [synth.make_invoice(rng) for _ in range(3)]
    synth.write_csv(FIX / "export.csv", synth.register_rows(csv_inv, 2), sep=";")
    out["csv"] = (FIX / "export.csv", csv_inv)

    good = (FIX / "digital.pdf").read_bytes()
    (FIX / "truncated.pdf").write_bytes(good[: len(good) // 3])
    (FIX / "garbage.png").write_bytes(b"\x89PNG\r\n\x1a\n" + os.urandom(2000))
    (FIX / "fake.xlsx").write_bytes(b"PK\x03\x04" + b"junk" * 100)
    (FIX / "empty.csv").write_bytes(b"")
    (FIX / "evil.exe").write_bytes(b"MZ\x90\x00")
    (FIX / "pdf_as_png.png").write_bytes(good)
    out["corrupt"] = {k: FIX / k for k in ("truncated.pdf", "garbage.png", "fake.xlsx", "empty.csv",
                                            "evil.exe", "pdf_as_png.png")}
    return out
