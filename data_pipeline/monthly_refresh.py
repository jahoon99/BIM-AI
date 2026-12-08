"""
월 1회 자동 갱신 (Windows 작업 스케줄러에서 실행).

순서:
  1. 슬랙 봇(slack_bot.py)이 켜져 있으면 잠시 끈다. (봇이 열어 둔 로컬 벡터DB를 재구축이 고치는 동안 충돌을 막기 위함)
  2. 현장 목록 갱신(data_pipeline/project_registry.py)과 검토리스트 사례 모으기(data_pipeline/review_list_ingest.py)·체크리스트 모으기(data_pipeline/checklist_ingest.py)
  3. 벡터DB 재구축: data_pipeline/rebuild_vector_index.py (이어서 채우기, 끝나면 NAS 00_시스템인덱스에 원본 저장)
  4. 레빗 패밀리 목록 갱신: data_pipeline/family_index.py
  5. 1에서 껐던 봇을 다시 켠다. (start_hidden_server.vbs → 서버 동기화 후 봇 시작)

기록: logs/monthly_refresh_YYYYMMDD_HHMM.log

사용법:
    python data_pipeline/monthly_refresh.py              # 전체 실행
    python data_pipeline/monthly_refresh.py --no-restart # 끝난 뒤 봇을 다시 켜지 않음
    python data_pipeline/monthly_refresh.py --dry-run    # 실제 실행 없이 할 일만 출력

작업 스케줄러 등록: register_monthly_refresh.ps1 (저장소 최상위)
"""
import argparse
import datetime
import os
import subprocess
import sys
import time

BASE_DIR = os.path.abspath(os.path.dirname(os.path.dirname(__file__)))
LOG_DIR = os.path.join(BASE_DIR, "logs")
BOT_SCRIPT = "slack_bot.py"
BOT_LAUNCHER = os.path.join(BASE_DIR, "start_hidden_server.vbs")

# 작업 스케줄러에서 pythonw로 돌 때 콘솔 창이 뜨지 않게 한다
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

STEPS = [
    ("현장 목록(project_registry) 갱신", [os.path.join("data_pipeline", "project_registry.py")]),
    ("검토리스트 사례 모으기", [os.path.join("data_pipeline", "review_list_ingest.py")]),
    ("체크리스트 모으기", [os.path.join("data_pipeline", "checklist_ingest.py")]),
    ("벡터DB 재구축", [os.path.join("data_pipeline", "rebuild_vector_index.py")]),
    ("레빗 패밀리 목록 갱신", [os.path.join("data_pipeline", "family_index.py")]),
]


def _ps(command):
    """PowerShell 한 줄 실행 후 표준출력을 돌려준다."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=NO_WINDOW,
    )
    return out.stdout.strip()


def find_bot_pids():
    """slack_bot.py를 실행 중인 python 프로세스 번호 목록."""
    text = _ps(
        "Get-CimInstance Win32_Process -Filter \"name='python.exe' or name='pythonw.exe'\" | "
        "Where-Object { $_.CommandLine -like '*" + BOT_SCRIPT + "*' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    return [int(x) for x in text.split() if x.strip().isdigit()]


def stop_bot(pids, log):
    for pid in pids:
        _ps("Stop-Process -Id {0} -Force -ErrorAction SilentlyContinue".format(pid))
    for _ in range(20):
        if not find_bot_pids():
            return True
        time.sleep(1)
    log("[경고] 봇 프로세스가 아직 남아 있습니다: {0}".format(find_bot_pids()))
    return False


def start_bot(log):
    if not os.path.exists(BOT_LAUNCHER):
        log("[경고] 봇 실행 파일이 없습니다: " + BOT_LAUNCHER)
        return False
    subprocess.Popen(["wscript.exe", BOT_LAUNCHER], cwd=BASE_DIR)
    return True


def run_step(name, args, log_file, log):
    log("=== {0} 시작: python {1}".format(name, " ".join(args)))
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    t0 = time.time()
    log_file.flush()
    python = sys.executable
    if os.path.basename(python).lower() == "pythonw.exe":
        python = os.path.join(os.path.dirname(python), "python.exe")
    proc = subprocess.run([python, "-u"] + args, cwd=BASE_DIR, env=env,
                          stdout=log_file, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
    log("=== {0} 끝: 종료코드 {1}, {2:.0f}초".format(name, proc.returncode, time.time() - t0))
    return proc.returncode


def main():
    ap = argparse.ArgumentParser(description="월 1회 벡터DB·패밀리 목록 자동 갱신")
    ap.add_argument("--no-restart", action="store_true", help="끝난 뒤 봇을 다시 켜지 않음")
    ap.add_argument("--dry-run", action="store_true", help="실제 실행 없이 할 일만 출력")
    args = ap.parse_args()

    os.makedirs(LOG_DIR, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
    log_path = os.path.join(LOG_DIR, "monthly_refresh_{0}.log".format(stamp))

    with open(log_path, "a", encoding="utf-8") as log_file:
        def log(msg):
            line = "[{0}] {1}".format(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
            print(line, flush=True)
            log_file.write(line + "\n")
            log_file.flush()

        log("월간 자동 갱신 시작 (폴더: {0})".format(BASE_DIR))
        bot_pids = find_bot_pids()
        log("실행 중인 봇 프로세스: {0}".format(bot_pids or "없음"))
        if args.dry_run:
            for name, step_args in STEPS:
                log("[dry-run] {0}: python {1}".format(name, " ".join(step_args)))
            log("[dry-run] 봇 재시작: {0}".format("예" if bot_pids and not args.no_restart else "아니오"))
            return 0

        if bot_pids:
            log("봇을 잠시 끕니다.")
            stop_bot(bot_pids, log)

        codes = []
        try:
            for name, step_args in STEPS:
                codes.append(run_step(name, step_args, log_file, log))
        finally:
            if bot_pids and not args.no_restart:
                log("봇을 다시 켭니다 (서버 동기화 후 시작).")
                start_bot(log)

        ok = all(c == 0 for c in codes)
        log("월간 자동 갱신 {0} / 기록: {1}".format("완료" if ok else "일부 실패", log_path))
        return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
