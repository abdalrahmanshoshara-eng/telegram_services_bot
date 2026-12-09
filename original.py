# from concurrent.futures import ProcessPoolExecutor, as_completed
# import itertools
# import os
# import string
# import time
# from pathlib import Path

# import rarfile

# if os.name == "nt":
#     default_unrar = Path(r"C:\Program Files\WinRAR\UnRAR.exe")
#     if default_unrar.exists():
#         rarfile.UNRAR_TOOL = str(default_unrar)

# FULL_CHARSET: str = (
#     string.digits
#     + string.ascii_lowercase
#     + string.ascii_uppercase
#     + string.punctuation
# )

# KNOWN_PASSWORDS: list[str] = [
#     "1234",
#     "12345",
#     "123456",
#     "12345678",
#     "123456789",
#     "admin",
#     "password",
#     "qwerty",
#     "1111",
#     "0000",
#     "abc123",
# ]

# COMMON_SUFFIXES: list[str] = [
#     "",
#     "1",
#     "12",
#     "123",
#     "1234",
#     "!",
#     "@",
#     "2024",
#     "2025",
#     "2026",
# ]


# class PassBreakError(RuntimeError):
#     pass


# class _SearchLimitsExceeded(PassBreakError):
#     pass


# def _generate_rule_candidates(base_words: list[str]) -> list[str]:
#     """يولّد صيغاً مرجّحة شائعة من الكلمات المعروفة (أصل، أول حرف كبير، مع لواحق شائعة)."""
#     seen: set[str] = set()
#     candidates: list[str] = []

#     for word in base_words:
#         variants = {word, word.capitalize(), word.upper()}
#         for v in variants:
#             for suffix in COMMON_SUFFIXES:
#                 candidate = f"{v}{suffix}"
#                 if candidate and candidate not in seen:
#                     seen.add(candidate)
#                     candidates.append(candidate)

#     return candidates


# def _try_password_on_file(
#     rar_path: str,
#     target_name: str,
#     password: str,
#     read_bytes: int = 8,
# ) -> tuple[bool, float]:
#     """يجرب كلمة مرور واحدة على ملف محدد داخل الأرشيف ويعيد (نجاح/فشل, الزمن بالثواني)."""
#     req_start = time.perf_counter()
#     try:
#         with rarfile.RarFile(rar_path) as archive:
#             with archive.open(target_name, pwd=password) as entry:
#                 entry.read(read_bytes)
#         return True, time.perf_counter() - req_start
#     except (
#         rarfile.BadRarFile,
#         rarfile.RarWrongPassword,
#         rarfile.RarCRCError,
#         RuntimeError,
#         EOFError,
#     ):
#         return False, time.perf_counter() - req_start


# def _worker_chunk(
#     rar_path: str,
#     target_name: str,
#     passwords: list[str],
#     read_bytes: int,
# ) -> tuple[str | None, int, float]:
#     """ينفّذ مجموعة كلمات مرور داخل عملية مستقلة ويعيد (الكلمة الصحيحة أو None, عدد المحاولات, آخر زمن)."""
#     last_elapsed = 0.0
#     for idx, pwd in enumerate(passwords, start=1):
#         ok, elapsed = _try_password_on_file(rar_path, target_name, pwd, read_bytes)
#         last_elapsed = elapsed
#         if ok:
#             return pwd, idx, elapsed
#     return None, len(passwords), last_elapsed


# def _run_batch(
#     rar_path: str,
#     target_name: str,
#     candidates_iter,
#     stage_name: str,
#     length_label: str | int,
#     workers: int,
#     batch_size: int,
#     read_bytes: int,
#     log_every: int,
#     log_each_attempt: bool,
#     max_attempts: int | None,
#     max_seconds: float | None,
#     start_time: float,
#     total_attempts: int,
# ) -> tuple[str | None, int]:
#     """يشغّل دفعات من كلمات المرور (تسلسلياً أو بالتوازي) مع مراقبة الحدود والـ logs."""
#     attempts = total_attempts

#     def _check_limits(last_pwd: str) -> None:
#         if max_attempts is not None and attempts >= max_attempts:
#             raise _SearchLimitsExceeded(
#                 f"تم الوصول إلى الحد الأقصى للمحاولات ({max_attempts}) عند الكلمة '{last_pwd}'."
#             )
#         if max_seconds is not None and (time.perf_counter() - start_time) >= max_seconds:
#             raise _SearchLimitsExceeded(
#                 f"تم تجاوز الحد الزمني المسموح ({max_seconds:.1f}s) عند الكلمة '{last_pwd}'."
#             )

#     if workers <= 1:
#         for pwd in candidates_iter:
#             attempts += 1
#             ok, req_elapsed = _try_password_on_file(rar_path, target_name, pwd, read_bytes)
#             total_elapsed = time.perf_counter() - start_time

#             if ok:
#                 print(
#                     f"[LOG] Success ({stage_name}) on attempt {attempts} | "
#                     f"password='{pwd}' | attempt_time={req_elapsed:.4f}s | "
#                     f"total_time={total_elapsed:.2f}s",
#                     flush=True,
#                 )
#                 return pwd, attempts

#             if log_each_attempt:
#                 print(
#                     f"[LOG] Attempt {attempts} | stage={stage_name} | len={length_label} | "
#                     f"pwd='{pwd}' | attempt_time={req_elapsed:.4f}s",
#                     flush=True,
#                 )

#             if log_every > 0 and attempts % log_every == 0:
#                 speed = attempts / total_elapsed if total_elapsed > 0 else 0.0
#                 print(
#                     f"[LOG] Progress: attempts={attempts} | stage={stage_name} | "
#                     f"len={length_label} | pwd='{pwd}' | attempt_time={req_elapsed:.4f}s | "
#                     f"avg_speed={speed:.2f} req/s | elapsed={total_elapsed:.2f}s",
#                     flush=True,
#                 )

#             _check_limits(pwd)

#         return None, attempts

#     # التنفيذ المتوازي على دفعات باستخدام ProcessPoolExecutor
#     with ProcessPoolExecutor(max_workers=workers) as executor:
#         while True:
#             chunk = list(itertools.islice(candidates_iter, batch_size))
#             if not chunk:
#                 break

#             # تقسيم الدفعة على العمال
#             sub_chunks = [chunk[i::workers] for i in range(workers)]
#             sub_chunks = [sc for sc in sub_chunks if sc]
#             futures = [
#                 executor.submit(_worker_chunk, rar_path, target_name, sc, read_bytes)
#                 for sc in sub_chunks
#             ]

#             batch_attempts = 0
#             last_pwd = chunk[-1]
#             last_req_time = 0.0
#             found_pwd: str | None = None

#             for fut in as_completed(futures):
#                 res_pwd, done_count, req_time = fut.result()
#                 batch_attempts += done_count
#                 last_req_time = req_time
#                 if res_pwd is not None and found_pwd is None:
#                     found_pwd = res_pwd

#             attempts += batch_attempts
#             total_elapsed = time.perf_counter() - start_time

#             if found_pwd is not None:
#                 print(
#                     f"[LOG] Success ({stage_name}) near attempt {attempts} | "
#                     f"password='{found_pwd}' | attempt_time={last_req_time:.4f}s | "
#                     f"total_time={total_elapsed:.2f}s",
#                     flush=True,
#                 )
#                 return found_pwd, attempts

#             if log_every > 0 and (attempts // log_every) > ((attempts - batch_attempts) // log_every):
#                 speed = attempts / total_elapsed if total_elapsed > 0 else 0.0
#                 print(
#                     f"[LOG] Progress: attempts={attempts} | stage={stage_name} | "
#                     f"len={length_label} | pwd='{last_pwd}' | attempt_time={last_req_time:.4f}s | "
#                     f"avg_speed={speed:.2f} req/s | elapsed={total_elapsed:.2f}s",
#                     flush=True,
#                 )

#             _check_limits(last_pwd)

#     return None, attempts


# def pass_break(
#     source: Path,
#     destination: Path,
#     min_len: int = 4,
#     max_len: int = 9,
#     charset: str | None = None,
#     known_passwords: list[str] | None = None,
#     use_rules: bool = True,
#     workers: int = 1,
#     batch_size: int = 64,
#     read_bytes: int = 8,
#     log_every: int = 250,
#     log_each_attempt: bool = False,
#     max_attempts: int | None = 50000,
#     max_seconds: float | None = 300.0,
# ) -> str:
#     """
#     يفحص القائمة المعروفة أولاً، ثم الصيغ المرجّحة (إن فُعّلت)، ثم Brute Force
#     مع دعم التوازي وحدود الأمان وسجلات الأداء.
#     """
#     source_path = Path(source)
#     _ = Path(destination)  # محفوظ للاستخدام المستقبلي عند فك الأرشيف

#     if min_len < 1 or max_len < min_len:
#         raise PassBreakError("نطاق أطوال كلمات المرور غير صالح.")

#     if workers < 1:
#         raise PassBreakError("عدد العمليات المتوازية (workers) يجب أن يكون 1 أو أكثر.")

#     if read_bytes < 1:
#         raise PassBreakError("عدد البايتات المقروءة (read_bytes) يجب أن يكون 1 أو أكثر.")

#     if not source_path.exists():
#         raise PassBreakError("الملف غير موجود.")

#     if not source_path.is_file():
#         raise PassBreakError("المسار المحدد ليس ملفاً.")

#     if charset is None:
#         charset = FULL_CHARSET

#     if not charset:
#         raise PassBreakError("مجموعة الأحرف (charset) فارغة.")

#     wordlist = KNOWN_PASSWORDS if known_passwords is None else known_passwords

#     try:
#         with rarfile.RarFile(source_path) as archive:
#             members = [m for m in archive.infolist() if not m.is_dir()]
#     except (rarfile.Error, OSError) as error:
#         raise PassBreakError("الملف ليس أرشيف RAR صالحاً.") from error

#     if not members:
#         raise PassBreakError("الأرشيف فارغ ولا يحتوي على ملفات لاختبار كلمة المرور.")

#     # اختيار أصغر ملف داخل الأرشيف لتقليل زمن الفحص لكل محاولة
#     target = min(members, key=lambda m: getattr(m, "file_size", 0))
#     target_name = target.filename
#     rar_path_str = str(source_path)

#     attempts = 0
#     start_time = time.perf_counter()

#     try:
#         # 1) القائمة المعروفة مباشرة
#         print(
#             f"[LOG] Starting known passwords check ({len(wordlist)} candidates)",
#             flush=True,
#         )
#         found, attempts = _run_batch(
#             rar_path=rar_path_str,
#             target_name=target_name,
#             candidates_iter=iter(wordlist),
#             stage_name="known",
#             length_label="list",
#             workers=1,
#             batch_size=1,
#             read_bytes=read_bytes,
#             log_every=log_every,
#             log_each_attempt=log_each_attempt,
#             max_attempts=max_attempts,
#             max_seconds=max_seconds,
#             start_time=start_time,
#             total_attempts=attempts,
#         )
#         if found is not None:
#             return found

#         # 2) الصيغ المرجّحة والقواعد من القائمة المعروفة
#         if use_rules and wordlist:
#             rule_candidates = _generate_rule_candidates(wordlist)
#             print(
#                 f"[LOG] Starting rule-based candidates check ({len(rule_candidates)} candidates)",
#                 flush=True,
#             )
#             found, attempts = _run_batch(
#                 rar_path=rar_path_str,
#                 target_name=target_name,
#                 candidates_iter=iter(rule_candidates),
#                 stage_name="rules",
#                 length_label="rule",
#                 workers=workers,
#                 batch_size=batch_size,
#                 read_bytes=read_bytes,
#                 log_every=log_every,
#                 log_each_attempt=log_each_attempt,
#                 max_attempts=max_attempts,
#                 max_seconds=max_seconds,
#                 start_time=start_time,
#                 total_attempts=attempts,
#             )
#             if found is not None:
#                 return found

#         # 3) الانتقال إلى Brute Force حسب الطول ومجموعة الأحرف
#         print(
#             "[LOG] Password not found in known/rule lists. Switching to Brute Force...",
#             flush=True,
#         )
#         for length in range(min_len, max_len + 1):
#             print(f"[LOG] Starting search at length: {length}", flush=True)
#             combo_iter = ("".join(combo) for combo in itertools.product(charset, repeat=length))
#             found, attempts = _run_batch(
#                 rar_path=rar_path_str,
#                 target_name=target_name,
#                 candidates_iter=combo_iter,
#                 stage_name="bruteforce",
#                 length_label=length,
#                 workers=workers,
#                 batch_size=batch_size,
#                 read_bytes=read_bytes,
#                 log_every=log_every,
#                 log_each_attempt=log_each_attempt,
#                 max_attempts=max_attempts,
#                 max_seconds=max_seconds,
#                 start_time=start_time,
#                 total_attempts=attempts,
#             )
#             if found is not None:
#                 return found

#     except _SearchLimitsExceeded as limit_exc:
#         raise PassBreakError(str(limit_exc)) from limit_exc

#     raise PassBreakError("لم يتم العثور على كلمة المرور ضمن النطاق المحدد.")


# if __name__ == "__main__":
#     try:
#         found_password = pass_break(
#             source=Path("archive.rar"),
#             destination=Path("extracted"),
#             min_len=8,
#             max_len=10,
#             charset=FULL_CHARSET,
#             known_passwords=KNOWN_PASSWORDS,
#             use_rules=True,
#             workers=1,
#             read_bytes=8,
#             log_every=250,
#             log_each_attempt=False,
#             max_attempts=50000,
#             max_seconds=300.0,
#         )
#         print(f"Found password: {found_password}", flush=True)
#     except PassBreakError as exc:
#         print(f"Error: {exc}", flush=True)

