"""Golden corpus: chạy đúng đường ống thật của ứng dụng trên dữ liệu mẫu đã chốt.

``tests/corpus/{android,ios}`` là chứng cứ cố định (commit vào Git). Test chạy
``analyze_job`` — cùng hàm mà giao diện gọi khi phân tích — rồi so toàn bộ kết quả trong
case DB với ``tests/corpus/expected.json``. Nhờ vậy mọi thay đổi làm lệch kết quả phân
tích (số tin, thứ tự, cột hiển thị, phân giải tệp đính kèm, phục hồi...) đều bị phát hiện.

Cố ý đổi hành vi thì cập nhật lại kỳ vọng sau khi xem diff::

    python tests/corpus/make_corpus.py            # chỉ khi đổi chính dữ liệu mẫu
    python -m tests.test_golden_corpus --write    # ghi lại expected.json
"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from zalo_analyzer.core.jobs import analyze_job
from zalo_analyzer.core.reporter import Reporter
from zalo_analyzer.core.store.case_store import CaseStore, Query

HERE = Path(__file__).resolve().parent
CORPUS = HERE / "corpus"
EXPECTED = CORPUS / "expected.json"
TZ = 7.0                       # múi giờ hiển thị cố định để cột thời gian không phụ thuộc máy chạy
DATASETS = ("android", "ios")

# Các khóa meta ổn định giữa các lần chạy (bỏ created_utc, source_dir, audit... vì chứa đường dẫn/thời điểm).
META_FIELDS = (
    "store_schema", "platform", "message_count", "conversation_count", "contacts_count",
    "contacts_total", "call_total", "call_outgoing", "call_missed", "recovered_total",
    "recovered_deleted", "recovered_edited", "recovered_sent", "recovered_seen",
    "recovered_attr", "attachment_total", "attachment_found",
)
REBUILD = ("Nếu thay đổi là cố ý: python tests/corpus/make_corpus.py && "
           "python -m tests.test_golden_corpus --write")


def evidence_hashes() -> dict[str, str]:
    """SHA-256 từng tệp chứng cứ: phân tích chỉ được ĐỌC, không được sửa ảnh."""
    out: dict[str, str] = {}
    for name in DATASETS:
        for path in sorted((CORPUS / name).rglob("*")):
            if path.is_file():
                out[path.relative_to(CORPUS).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def analyze(name: str, root: Path) -> Path:
    """Chạy analyze_job (đường ống thật, có sink ghi case DB ngay) và trả về case DB."""
    case_dir, work = root / name / "cases", root / name / "work"
    case_dir.mkdir(parents=True)
    work.mkdir(parents=True)
    out = analyze_job(Reporter(), {
        "source": str(CORPUS / name), "work_dir": str(work), "case_dir": str(case_dir),
        "recover": True, "case_name": name,
    })
    return Path(out["case_path"])


def snapshot(db_path: Path) -> dict:
    """Kết quả nhìn thấy được từ case DB: meta, cột, dòng, danh bạ, cuộc gọi, đính kèm."""
    store = CaseStore(db_path)
    try:
        meta = store.meta()
        out: dict = {key: meta.get(key) for key in META_FIELDS}
        out["labels"] = store.labels(TZ)
        out["visible"] = store.visible_keys()
        out["rows"] = [list(row) for _row_id, row in store.page(Query(), 0, 500, TZ)]
        out["contacts"] = [list(row) for row in store.contacts(TZ, limit=None)]
        out["calls"] = [list(row) for row in store.calls(TZ, limit=None)]
        out["attachments"] = store.attachment_links()
        return out
    finally:
        store.close()


def build_expected(root: Path) -> dict:
    return {name: snapshot(analyze(name, root)) for name in DATASETS}


class GoldenCorpusTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.root = Path(cls._tmp.name)
        cls.before = evidence_hashes()
        cls.actual = build_expected(cls.root)
        cls.after = evidence_hashes()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_evidence_files_are_not_modified(self):
        self.assertEqual(self.before, self.after, "Phân tích không được sửa tệp chứng cứ")

    def test_corpus_matches_expected(self):
        want = json.loads(EXPECTED.read_text(encoding="utf-8"))
        self.assertEqual(sorted(self.actual), sorted(want))
        for name in sorted(want):
            for key, expected in want[name].items():
                self.assertEqual(self.actual[name][key], expected, f"{name}.{key}\n{REBUILD}")


def main(argv: list[str]) -> int:
    if "--write" not in argv:
        print(__doc__)
        print("Thiếu cờ --write: không có gì được ghi.")
        return 2
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        data = build_expected(Path(tmp))
    # newline="\n": trên Windows vẫn ghi LF, tránh diff rác CRLF/LF mỗi lần dựng lại
    EXPECTED.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                        encoding="utf-8", newline="\n")
    print(f"Đã ghi {EXPECTED.relative_to(HERE.parent)} ({len(data)} bộ dữ liệu)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
