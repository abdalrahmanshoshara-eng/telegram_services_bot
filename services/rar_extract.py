import shutil
import tempfile
from pathlib import Path

import rarfile


class RarExtractError(RuntimeError):
    pass


MAX_MEMBERS = 500


def extract_rar_to_zip(source: Path, output_zip: Path) -> int:
    """يفك أرشيف RAR غير مشفّر ويعيد محتوياته في ملف ZIP. يعيد عدد الملفات."""
    if not source.exists():
        raise RarExtractError("الملف غير موجود.")

    try:
        archive = rarfile.RarFile(source)
    except rarfile.Error as error:
        raise RarExtractError("الملف ليس أرشيف RAR صالحًا.") from error

    with archive, tempfile.TemporaryDirectory(prefix="rar_extract_") as temp_dir:
        if archive.needs_password():
            raise RarExtractError(
                "الأرشيف مشفّر بكلمة مرور، وهذه الخدمة تعمل مع الأرشيفات غير المشفّرة فقط."
            )

        members = [m for m in archive.infolist() if not m.is_dir()]
        if len(members) > MAX_MEMBERS:
            raise RarExtractError(f"عدد الملفات يتجاوز الحد ({MAX_MEMBERS}).")

        destination = Path(temp_dir).resolve()
        for member in archive.infolist():
            target = (destination / member.filename).resolve()
            if destination != target and destination not in target.parents:
                raise RarExtractError("الأرشيف يحتوي مسارًا غير آمن.")

        try:
            archive.extractall(destination)
        except rarfile.PasswordRequired as error:
            raise RarExtractError(
                "أحد الملفات داخل الأرشيف مشفّر بكلمة مرور، ولا تدعم الخدمة ذلك."
            ) from error
        except rarfile.Error as error:
            raise RarExtractError(f"تعذّر فك الأرشيف: {error}") from error

        base = output_zip.with_suffix("")
        shutil.make_archive(str(base), "zip", destination)

    return len(members)