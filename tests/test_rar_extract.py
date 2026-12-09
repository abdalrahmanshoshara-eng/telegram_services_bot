import pytest
from services.rar_extract import RarExtractError, extract_rar_to_zip


def test_missing_file_raises(tmp_path):
    with pytest.raises(RarExtractError):
        extract_rar_to_zip(tmp_path / "missing.rar", tmp_path / "out.zip")


def test_invalid_file_raises(tmp_path):
    fake = tmp_path / "fake.rar"
    fake.write_bytes(b"not a rar archive")
    with pytest.raises(RarExtractError):
        extract_rar_to_zip(fake, tmp_path / "out.zip")