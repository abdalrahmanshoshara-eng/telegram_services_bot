import pytest
from services.pass_break import PassBreakError, pass_break


def test_missing_file_raises(tmp_path):
    with pytest.raises(PassBreakError):
        pass_break(tmp_path / "missing.rar", tmp_path / "out.rar")


def test_invalid_file_raises(tmp_path):
    fake = tmp_path / "fake.rar"
    fake.write_bytes(b"not a rar archive")
    with pytest.raises(PassBreakError):
        pass_break(fake, tmp_path / "out.rar")