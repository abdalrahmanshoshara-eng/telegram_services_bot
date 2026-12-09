from pathlib import Path
import hashlib
import shutil
import subprocess
import threading
import time

KNOWN_PASSWORDS: list[str] = [
    "1234",
    "12345",
    "123456",
    "12345678",
    "123456789",
    "admin",
    "password",
    "qwerty",
    "1111",
    "0000",
    "abc123",
]

COMMON_SUFFIXES: list[str] = [
    "",
    "1",
    "12",
    "123",
    "1234",
    "!",
    "@",
    "2024",
    "2025",
    "2026",
]


class PassBreakError(RuntimeError):
    pass


class PassCancelledError(PassBreakError):
    pass


def _generate_rule_candidates(base_words: list[str]) -> list[str]:
    seen: set[str] = set()
    candidates: list[str] = []

    for word in base_words:
        variants = {word, word.capitalize(), word.upper()}
        for v in variants:
            for suffix in COMMON_SUFFIXES:
                candidate = f"{v}{suffix}"
                if candidate and candidate not in seen:
                    seen.add(candidate)
                    candidates.append(candidate)

    return candidates


def _find_tool(candidates: list[str]) -> str | None:
    for name in candidates:
        found = shutil.which(name)
        if found:
            return found
        p = Path(name)
        if p.exists():
            return str(p)
    return None


def _resolve_common_pass_file(
    source_path: Path,
    destination_path: Path,
    wordlist_path: str | Path | None = None,
) -> Path | None:
    if wordlist_path:
        p = Path(wordlist_path)
        if p.exists() and p.is_file():
            return p

    project_root = Path(__file__).resolve().parent.parent
    search_candidates = [
        project_root / "common_pass.txt",
        project_root / "common_passwords.txt",
        Path(__file__).resolve().parent / "common_pass.txt",
        Path.cwd() / "common_pass.txt",
        destination_path.parent / "common_pass.txt",
        source_path.parent / "common_pass.txt",
    ]
    for candidate in search_candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def _extract_hashcat_payload(stdout_text: str) -> tuple[str | None, int | None]:
    """
    يستخرج جزء الهاش الخام فقط (بدون اسم الملف) ويحدد مود Hashcat:
    - 13000 لـ RAR5 ($rar5$)
    - 12500 لـ RAR3/RAR4 ($RAR3$)
    """
    for raw_line in stdout_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        idx5 = line.find("$rar5$")
        if idx5 != -1:
            return line[idx5:].strip(), 13000

        idx3 = line.find("$RAR3$")
        if idx3 != -1:
            return line[idx3:].strip(), 12500

    return None, None


def _mask_token_for_charset(charset: str | None) -> tuple[str, list[str]]:
    if not charset:
        return "?a", []

    unique_chars = "".join(dict.fromkeys(charset))
    digits = set("0123456789")
    lower = set("abcdefghijklmnopqrstuvwxyz")
    upper = set("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    punct = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")

    cset = set(unique_chars)
    if cset == digits:
        return "?d", []
    if cset == lower:
        return "?l", []
    if cset == upper:
        return "?u", []
    if cset == (digits | lower | upper | punct):
        return "?a", []

    escaped = unique_chars.replace('"', '\\"')
    return "?1", ["-1", escaped]


def _read_cracked_from_pot(pot_file: Path, hash_payload: str) -> str | None:
    if not pot_file.exists():
        return None
    for line in pot_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip() or ":" not in line:
            continue
        left, right = line.rsplit(":", 1)
        if left.strip() == hash_payload:
            return right
    return None


def _check_hashcat_show(
    hashcat_bin: str,
    hash_mode: int,
    hash_file: Path,
    pot_file: Path,
    hash_payload: str,
) -> str | None:
    cracked = _read_cracked_from_pot(pot_file, hash_payload)
    if cracked is not None:
        return cracked

    cmd = [
        hashcat_bin,
        "-m",
        str(hash_mode),
        "--show",
        "--potfile-path",
        str(pot_file),
        str(hash_file),
    ]
    proc = subprocess.run(
        cmd,
        cwd=str(Path(hashcat_bin).parent),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    for line in proc.stdout.splitlines():
        if ":" in line:
            left, right = line.rsplit(":", 1)
            if left.strip() == hash_payload and right:
                return right
    return None


def _build_stage_session_paths(
    destination_path: Path,
    hash_payload: str,
    stage_tag: str,
) -> tuple[str, Path, Path, Path]:
    base_dir = destination_path.parent if destination_path.suffix else destination_path
    sessions_root = base_dir / "hashcat_sessions"
    digest_id = hashlib.sha256(hash_payload.encode("utf-8")).hexdigest()[:12]
    session_dir = sessions_root / f"rar_{digest_id}"
    session_dir.mkdir(parents=True, exist_ok=True)

    session_name = f"rar_{digest_id}_{stage_tag}"
    restore_file = session_dir / f"{session_name}.restore"
    pot_file = session_dir / "hashcat.potfile"
    return session_name, restore_file, pot_file, session_dir


def _build_hashcat_cmd(
    hashcat_bin: str,
    hash_mode: int,
    session_name: str,
    restore_file: Path,
    pot_file: Path,
    hash_file: Path,
    stage_args: list[str],
) -> list[str]:
    cmd = [
        hashcat_bin,
        "-m",
        str(hash_mode),
        "--session",
        session_name,
        "--restore-file-path",
        str(restore_file),
        "--potfile-path",
        str(pot_file),
    ]
    if restore_file.exists() and restore_file.stat().st_size > 0:
        cmd.append("--restore")
    cmd.extend([str(hash_file), *stage_args])
    return cmd


def _stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def _run_hashcat_cmd(
    cmd: list[str],
    timeout: float,
    cwd: str,
    cancel_event: threading.Event | None = None,
    on_popen=None,
) -> subprocess.CompletedProcess[str]:
    if cancel_event is not None and cancel_event.is_set():
        raise PassCancelledError("تم إيقاف العملية بناءً على طلب المستخدم.")

    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if callable(on_popen):
        on_popen(proc)

    deadline = time.perf_counter() + timeout
    stdout_chunks: list[str] = []
    stderr_chunks: list[str] = []

    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _stop_process(proc)
                raise PassCancelledError("تم إيقاف العملية بناءً على طلب المستخدم.")

            if time.perf_counter() >= deadline:
                _stop_process(proc)
                raise subprocess.TimeoutExpired(cmd, timeout)

            time.sleep(0.2)

        out_txt, err_txt = proc.communicate(timeout=2)
        if out_txt:
            stdout_chunks.append(out_txt)
        if err_txt:
            stderr_chunks.append(err_txt)
    finally:
        if callable(on_popen):
            on_popen(None)

    stdout_str = "".join(stdout_chunks)
    stderr_str = "".join(stderr_chunks)
    if stdout_str.strip():
        print(f"[HASHCAT STDOUT] {stdout_str.strip()}", flush=True)
    if stderr_str.strip():
        print(f"[HASHCAT STDERR] {stderr_str.strip()}", flush=True)

    return subprocess.CompletedProcess(cmd, proc.returncode or 0, stdout_str, stderr_str)


def pass_break(
    source: Path,
    destination: Path,
    min_len: int = 4,
    max_len: int = 6,
    charset: str | None = None,
    known_passwords: list[str] | None = None,
    wordlist_path: str | Path | None = None,
    use_rules: bool = True,
    use_bruteforce: bool = True,
    workers: int = 1,
    batch_size: int = 64,
    read_bytes: int = 8,
    log_every: int = 250,
    log_each_attempt: bool = False,
    max_attempts: int | None = 50000,
    max_seconds: float | None = 300.0,
    rar2john_cmd: str | None = None,
    hashcat_cmd: str | None = None,
    cancel_event: threading.Event | None = None,
    on_popen=None,
) -> str:
    _ = (workers, batch_size, read_bytes, log_every, log_each_attempt, max_attempts)

    if cancel_event is not None and cancel_event.is_set():
        raise PassCancelledError("تم إيقاف العملية بناءً على طلب المستخدم.")

    source_path = Path(source)
    destination_path = Path(destination)

    if min_len < 1 or max_len < min_len:
        raise PassBreakError("نطاق أطوال كلمات المرور غير صالح.")

    if not source_path.exists() or not source_path.is_file():
        raise PassBreakError("الملف غير موجود أو المسار غير صالح.")

    rar2john_bin = rar2john_cmd or _find_tool(
        [
            "rar2john",
            "rar2john.exe",
            r"C:\john\john-1.9.0-jumbo-1-win64\run\rar2john.exe",
            r"C:\john\run\rar2john.exe",
        ]
    )
    hashcat_bin = hashcat_cmd or _find_tool(
        [
            "hashcat",
            "hashcat.exe",
            r"C:\hashcat\hashcat.exe",
            r"C:\hashcat\hashcat-8.1.0\hashcat.exe",
        ]
    )

    if not rar2john_bin or not hashcat_bin:
        raise PassBreakError("لم يتم العثور على rar2john أو hashcat على الجهاز.")

    hashcat_cwd = str(Path(hashcat_bin).parent)
    rar2john_cwd = str(Path(rar2john_bin).parent)

    common_file = _resolve_common_pass_file(source_path, destination_path, wordlist_path)
    base_words: list[str] = []

    if common_file is not None:
        file_words = [
            line.rstrip("\r\n")
            for line in common_file.read_text(encoding="utf-8", errors="ignore").splitlines()
            if line.rstrip("\r\n") != ""
        ]
        base_words.extend(file_words)
        print(
            f"[LOG] Loaded {len(file_words)} passwords from '{common_file.name}'.",
            flush=True,
        )
    else:
        print("[LOG] common_pass.txt not found; using built-in fallback list.", flush=True)

    extra_words = KNOWN_PASSWORDS if known_passwords is None else known_passwords
    for w in extra_words:
        if w and w not in base_words:
            base_words.append(w)

    candidates: list[str] = list(dict.fromkeys(base_words))
    if use_rules and base_words:
        for item in _generate_rule_candidates(base_words):
            if item not in candidates:
                candidates.append(item)

    if cancel_event is not None and cancel_event.is_set():
        raise PassCancelledError("تم إيقاف العملية بناءً على طلب المستخدم.")

    total_budget = float(max_seconds) if max_seconds is not None else 300.0
    start_time = time.perf_counter()

    print(f"[LOG] Extracting RAR hash via rar2john ({source_path.name})...", flush=True)
    extract_proc = subprocess.run(
        [rar2john_bin, str(source_path)],
        cwd=rar2john_cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    if extract_proc.stderr.strip():
        print(f"[RAR2JOHN STDERR] {extract_proc.stderr.strip()}", flush=True)

    hash_payload, hash_mode = _extract_hashcat_payload(extract_proc.stdout)
    if extract_proc.returncode != 0 or not hash_payload or not hash_mode:
        err_msg = (
            extract_proc.stderr.strip()
            or "لم يتم استخراج هاش RAR صالح لـ Hashcat ($rar5$ أو $RAR3$)."
        )
        raise PassBreakError(f"تعذر استخراج بيانات الأرشيف: {err_msg}")

    s1_name, s1_restore, pot_file, session_dir = _build_stage_session_paths(
        destination_path, hash_payload, "s1"
    )
    hash_file = session_dir / "target.hash"
    words_file = session_dir / "wordlist.txt"

    hash_file.write_text(hash_payload + "\n", encoding="ascii")
    words_file.write_text("\n".join(candidates) + "\n", encoding="utf-8")

    print(
        f"[LOG] Extracted RAR hash for Hashcat (mode={hash_mode}, base_session=rar_{hashlib.sha256(hash_payload.encode('utf-8')).hexdigest()[:12]}).",
        flush=True,
    )

    # المرحلة 1: فحص قائمة الكلمات (-a 0) مع دعم --restore الخاص بالمرحلة الأولى
    print(
        f"[LOG] Stage 1 (Hashcat Wordlist -a 0): testing {len(candidates)} candidates...",
        flush=True,
    )
    remaining = max(1.0, total_budget - (time.perf_counter() - start_time))
    try:
        cmd_s1 = _build_hashcat_cmd(
            hashcat_bin=hashcat_bin,
            hash_mode=hash_mode,
            session_name=s1_name,
            restore_file=s1_restore,
            pot_file=pot_file,
            hash_file=hash_file,
            stage_args=["-a", "0", str(words_file)],
        )
        _run_hashcat_cmd(
            cmd_s1,
            timeout=remaining,
            cwd=hashcat_cwd,
            cancel_event=cancel_event,
            on_popen=on_popen,
        )
    except subprocess.TimeoutExpired:
        print("[LOG] Stage 1 timed out.", flush=True)

    found = _check_hashcat_show(hashcat_bin, hash_mode, hash_file, pot_file, hash_payload)
    if found:
        elapsed = time.perf_counter() - start_time
        print(f"[LOG] Found in Stage 1: '{found}' in {elapsed:.2f}s", flush=True)
        return found

    # المرحلة 2: التخمين بالقناع (-a 3) لكل طول مع جلسة وملف restore مستقل لكل طول
    if use_bruteforce:
        token, extra_args = _mask_token_for_charset(charset)
        print(
            f"[LOG] Stage 2 (Hashcat Mask -a 3): lengths {min_len}..{max_len} using {token}...",
            flush=True,
        )

        for length in range(min_len, max_len + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise PassCancelledError("تم إيقاف العملية بناءً على طلب المستخدم.")

            remaining = total_budget - (time.perf_counter() - start_time)
            if remaining <= 0:
                raise PassBreakError(
                    f"انتهت المهلة الزمنية ({total_budget:.0f}s) قبل إتمام البحث."
                )

            len_session_name, len_restore_file, _, _ = _build_stage_session_paths(
                destination_path, hash_payload, f"len{length}"
            )
            mask = token * length
            cmd_s2 = _build_hashcat_cmd(
                hashcat_bin=hashcat_bin,
                hash_mode=hash_mode,
                session_name=len_session_name,
                restore_file=len_restore_file,
                pot_file=pot_file,
                hash_file=hash_file,
                stage_args=["-a", "3", *extra_args, mask],
            )
            print(
                f"[LOG] Hashcat Brute-Force length={length} (mask={mask}) | remaining={remaining:.1f}s",
                flush=True,
            )

            try:
                _run_hashcat_cmd(
                    cmd_s2,
                    timeout=remaining,
                    cwd=hashcat_cwd,
                    cancel_event=cancel_event,
                    on_popen=on_popen,
                )
            except subprocess.TimeoutExpired:
                found = _check_hashcat_show(
                    hashcat_bin, hash_mode, hash_file, pot_file, hash_payload
                )
                if found:
                    elapsed = time.perf_counter() - start_time
                    print(f"[LOG] Found in Stage 2: '{found}' in {elapsed:.2f}s", flush=True)
                    return found
                raise PassBreakError(
                    f"انتهت المهلة الزمنية ({total_budget:.0f}s) عند الطول {length}."
                )

            found = _check_hashcat_show(
                hashcat_bin, hash_mode, hash_file, pot_file, hash_payload
            )
            if found:
                elapsed = time.perf_counter() - start_time
                print(f"[LOG] Found in Stage 2: '{found}' in {elapsed:.2f}s", flush=True)
                return found

    raise PassBreakError("لم يتم العثور على كلمة المرور ضمن القائمة ونطاق التخمين المحدد.")