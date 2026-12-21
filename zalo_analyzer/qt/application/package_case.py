"""Use case: đóng gói hồ sơ phục vụ lưu trữ/bàn giao."""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

from zalo_analyzer.core.evidence.integrity import sha256_file
from zalo_analyzer.core.evidence.manifest import manifest_path, read_manifest


class PackageCaseUseCase:
    """Gói case DB, sidecar SQLite, manifest, audit và hướng dẫn vào một ZIP."""

    def __init__(self, repo, runner=None) -> None:
        self._repo = repo
        self._runner = runner

    def execute_async(self, case_path: str | Path, output: str | Path,
                      listener) -> int:
        """Đóng gói trên luồng nền để giao diện không đứng khi hồ sơ lớn."""
        if self._runner is None:
            raise RuntimeError("PackageCaseUseCase cần JobRunner để chạy nền")

        def work(rp) -> dict:
            rp.status("Đang đóng gói hồ sơ…")
            rp.progress(10)
            result = self.execute(case_path, output)
            rp.progress(100)
            return {"path": str(result["path"]), "sha256": str(result["sha256"])}

        return self._runner.task("Đóng gói hồ sơ", "package", work, listener)

    def execute(self, case_path: str | Path, output: str | Path) -> dict:
        case = Path(case_path)
        if not case.is_file():
            raise FileNotFoundError("Không tìm thấy hồ sơ: " + str(case))
        out = Path(output)
        if out.suffix.lower() != ".zip":
            out = out.with_suffix(".zip")
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        manifest = read_manifest(case)
        try:
            with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(case, case.name)
                for suffix in ("-wal", "-shm", "-journal"):
                    sidecar = Path(str(case) + suffix)
                    if sidecar.is_file():
                        zf.write(sidecar, sidecar.name)
                manifest_file = manifest_path(case)
                if manifest_file.is_file():
                    zf.write(manifest_file, manifest_file.name)
                zf.writestr("manifest.json", json.dumps(
                    manifest, ensure_ascii=False, indent=2, default=str))
                zf.writestr("audit_log.json", json.dumps(
                    self._repo.audit_entries(case), ensure_ascii=False,
                    indent=2, default=str))
                zf.writestr("README.txt", (
                    "Gói hồ sơ Zalo Analyzer\n"
                    "========================\n"
                    "Gồm case DB, các tệp sidecar SQLite, manifest bằng chứng, "
                    "nhật ký audit và manifest.json.\n"
                    "Ảnh gốc không nằm trong gói; hãy lưu giữ ảnh gốc riêng "
                    "và đối chiếu SHA-256 trong manifest.\n"))
            tmp.replace(out)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        return {"path": out, "sha256": sha256_file(out)}
