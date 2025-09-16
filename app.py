import atexit
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox


# Preferred extensions when breaking ties between duplicate names
EXTENSION_PRIORITY: Dict[str, int] = {
    "pdf": 0,
    "pptx": 1,
    "ppt": 2,
    "key": 3,
    "docx": 4,
    "doc": 5,
}


class PresentationTimerApp(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Presentation Timer")
        self.geometry("700x500")

        self.extract_dir: Optional[Path] = None
        self.remaining_files: List[Path] = []
        self.presented_files: List[Path] = []
        self.current_file: Optional[Path] = None
        self.current_process: Optional[Tuple[str, object]] = None

        self.timer_running = False
        self.timer_job: Optional[str] = None
        self.time_remaining = 0

        self.minutes_var = tk.StringVar(value="3")
        self.current_file_var = tk.StringVar(value="No file selected")
        self.status_var = tk.StringVar(value="Upload a ZIP archive to begin.")
        self.timer_label_var = tk.StringVar(value="03:00")
        self.counter_var = tk.StringVar(value="Selected 0 / 0")
        self.total_files = 0

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def _build_ui(self) -> None:
        top_frame = tk.Frame(self)
        top_frame.pack(fill="x", padx=12, pady=10)

        upload_btn = tk.Button(top_frame, text="Upload ZIP", command=self.handle_upload)
        upload_btn.pack(side="left")

        tk.Label(top_frame, text="Timer (minutes):").pack(side="left", padx=(20, 4))
        minutes_entry = tk.Spinbox(top_frame, from_=1, to=30, textvariable=self.minutes_var, width=5)
        minutes_entry.pack(side="left")

        select_btn = tk.Button(top_frame, text="Select Next File", command=self.pick_next_file)
        select_btn.pack(side="right")
        self.select_btn = select_btn
        self.select_btn.config(state=tk.DISABLED)

        list_frame = tk.Frame(self)
        list_frame.pack(fill="both", expand=True, padx=12)

        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side="right", fill="y")

        listbox = tk.Listbox(list_frame, height=12)
        listbox.pack(side="left", fill="both", expand=True)
        listbox.config(yscrollcommand=scrollbar.set)
        scrollbar.config(command=listbox.yview)
        self.listbox = listbox

        info_frame = tk.Frame(self)
        info_frame.pack(fill="x", padx=12, pady=8)

        tk.Label(info_frame, textvariable=self.counter_var, anchor="w").pack(fill="x")
        tk.Label(info_frame, textvariable=self.current_file_var, anchor="w").pack(fill="x")

        timer_frame = tk.Frame(self)
        timer_frame.pack(fill="x", padx=12, pady=10)

        timer_label = tk.Label(timer_frame, textvariable=self.timer_label_var, font=("Helvetica", 32))
        timer_label.pack(side="left")

        buttons_frame = tk.Frame(timer_frame)
        buttons_frame.pack(side="right")

        start_btn = tk.Button(buttons_frame, text="Start Timer", command=self.start_timer)
        start_btn.pack(fill="x")
        self.start_btn = start_btn

        reset_btn = tk.Button(buttons_frame, text="Reset Timer", command=self.reset_timer)
        reset_btn.pack(fill="x", pady=(8, 0))

        status_label = tk.Label(self, textvariable=self.status_var, anchor="w")
        status_label.pack(fill="x", padx=12, pady=(0, 10))

    def handle_upload(self) -> None:
        zip_path = filedialog.askopenfilename(filetypes=[("ZIP archives", "*.zip")])
        if not zip_path:
            return

        try:
            files = self._extract_and_clean(zip_path)
        except Exception as exc:  # noqa: BLE001 - surface full error to user
            messagebox.showerror("Extraction error", f"Failed to extract ZIP file:\n{exc}")
            return

        if not files:
            messagebox.showwarning("No files", "No files were found inside the ZIP archive.")
            return

        self.remaining_files = files
        self.presented_files = []
        self.total_files = len(files)
        self._refresh_file_list()
        self.select_btn.config(state=tk.NORMAL)
        self.set_status(f"Loaded {len(files)} unique files.")
        self.current_file_var.set("No file selected")
        self.current_file = None
        self.close_current_file()
        self.reset_timer()
        self._update_counter()

    def _extract_and_clean(self, zip_path: str) -> List[Path]:
        if self.extract_dir and self.extract_dir.exists():
            shutil.rmtree(self.extract_dir, ignore_errors=True)

        self.extract_dir = Path(tempfile.mkdtemp(prefix="presentation_timer_"))
        atexit.register(lambda: shutil.rmtree(self.extract_dir, ignore_errors=True))

        with zipfile.ZipFile(zip_path, "r") as archive:
            self._secure_extractall(archive, self.extract_dir)

        all_files = sorted(p for p in self.extract_dir.rglob("*") if p.is_file())
        unique_files: Dict[str, Tuple[Path, int, float]] = {}
        removed = 0

        for path in all_files:
            key = self._normalize_name(path.stem)
            ext = path.suffix.lower().lstrip(".")
            priority = EXTENSION_PRIORITY.get(ext, 100)
            current = unique_files.get(key)
            mtime = path.stat().st_mtime

            if current is None:
                unique_files[key] = (path, priority, mtime)
                continue

            keep_path, keep_priority, keep_mtime = current
            replace = False

            if priority < keep_priority:
                replace = True
            elif priority == keep_priority and mtime > keep_mtime:
                replace = True

            if replace:
                try:
                    keep_path.unlink(missing_ok=True)
                except Exception:
                    pass
                unique_files[key] = (path, priority, mtime)
            else:
                try:
                    path.unlink(missing_ok=True)
                except Exception:
                    pass
            removed += 1

        if removed:
            self.set_status(f"Removed {removed} duplicates; kept {len(unique_files)} files.")

        files = [info[0] for info in unique_files.values() if info[0].exists()]
        files.sort(key=lambda p: p.name.lower())
        return files

    @staticmethod
    def _secure_extractall(archive: zipfile.ZipFile, target_dir: Path) -> None:
        for info in archive.infolist():
            member_name = PresentationTimerApp._decode_zip_name(info)
            member_path = Path(member_name)
            if member_path.is_absolute():
                raise ValueError(f"Archive contains absolute path: {member_name}")
            resolved_target = (target_dir / member_path).resolve()
            if not str(resolved_target).startswith(str(target_dir.resolve())):
                raise ValueError(f"Archive path escapes target directory: {member_name}")

        for info in archive.infolist():
            member_name = PresentationTimerApp._decode_zip_name(info)
            member_path = Path(member_name)
            destination = target_dir / member_path

            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue

            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, destination.open("wb") as target:
                shutil.copyfileobj(source, target)

    @staticmethod
    def _normalize_name(name: str) -> str:
        # Treat suffixes like "-0" or "_1" as duplicate markers and strip them off
        trimmed = re.sub(r"(?:[-_\s]+\d+)+$", "", name)
        simplified = re.sub(r"[^0-9a-zA-Z]+", "", trimmed)
        return simplified.lower()

    @staticmethod
    def _decode_zip_name(info: zipfile.ZipInfo) -> str:
        name = info.filename
        if info.flag_bits & 0x800:
            return name

        try:
            raw = name.encode("cp437", errors="strict")
        except UnicodeEncodeError:
            return name
        for encoding in ("cp949", "euc-kr", "utf-8"):
            try:
                return raw.decode(encoding)
            except UnicodeDecodeError:
                continue
        return name

    def _refresh_file_list(self) -> None:
        self.listbox.delete(0, tk.END)
        for path in self.remaining_files:
            display = str(path.relative_to(self.extract_dir)) if self.extract_dir else path.name
            self.listbox.insert(tk.END, display)

    def pick_next_file(self) -> None:
        if not self.remaining_files:
            messagebox.showinfo("Done", "All files have been presented.")
            self.select_btn.config(state=tk.DISABLED)
            return

        chosen = random.choice(self.remaining_files)
        self.remaining_files.remove(chosen)
        self.presented_files.append(chosen)
        self._refresh_file_list()
        self._update_counter()

        self.open_file(chosen)
        relative = str(chosen.relative_to(self.extract_dir)) if self.extract_dir else chosen.name
        presented_count = len(self.presented_files)
        self.current_file_var.set(f"Current file: {relative}")
        self.set_status(f"Selected {relative} ({presented_count}/{self.total_files})")

    def open_file(self, file_path: Path) -> None:
        self.close_current_file()

        try:
            if sys.platform == "darwin":
                self.current_process = self._open_on_macos(file_path)
            elif sys.platform == "win32":
                self.current_process = self._open_on_windows(file_path)
            else:
                self.current_process = self._open_on_linux(file_path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("Open file", f"Failed to open file:\n{exc}")
            self.current_process = None
            return

        self.current_file = file_path

    def _open_on_macos(self, file_path: Path) -> Tuple[str, subprocess.Popen]:
        if shutil.which("qlmanage"):
            cmd = ["qlmanage", "-p", str(file_path)]
        else:
            cmd = ["open", str(file_path)]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return ("darwin", proc)

    def _open_on_windows(self, file_path: Path) -> Tuple[str, int]:
        escaped = str(file_path).replace("'", "''")
        script = f"$p = Start-Process -FilePath '{escaped}' -PassThru; Write-Output $p.Id"
        proc = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command", script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        stdout, stderr = proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(stderr.strip() or "Unknown error launching file")
        stdout = stdout.strip()
        try:
            pid = int(stdout.splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise RuntimeError(f"Unexpected response when launching process: {stdout}") from exc
        return ("win32", pid)

    def _open_on_linux(self, file_path: Path) -> Tuple[str, Optional[subprocess.Popen]]:
        opener = shutil.which("xdg-open")
        if not opener:
            raise RuntimeError("Could not find xdg-open to launch files")
        proc = subprocess.Popen([opener, str(file_path)])
        return ("linux", proc)

    def close_current_file(self) -> None:
        if not self.current_process:
            return

        platform_tag, handle = self.current_process
        try:
            if platform_tag == "darwin":
                proc = handle
                if isinstance(proc, subprocess.Popen) and proc.poll() is None:
                    proc.terminate()
            elif platform_tag == "win32":
                pid = handle
                script = f"try {{ Stop-Process -Id {pid} -Force -ErrorAction Stop }} catch {{ }}"
                subprocess.Popen(["powershell", "-NoProfile", "-Command", script])
            elif platform_tag == "linux":
                proc = handle
                if isinstance(proc, subprocess.Popen) and proc.poll() is None:
                    proc.terminate()
        finally:
            self.current_process = None
            self.current_file = None
            self.current_file_var.set("No file selected")

    def start_timer(self) -> None:
        if self.timer_running:
            return
        if not self.current_process or not self.current_file:
            messagebox.showinfo("No file", "Select a file before starting the timer.")
            return
        try:
            minutes = float(self.minutes_var.get())
        except ValueError:
            messagebox.showerror("Timer", "Please enter a valid number of minutes.")
            return
        if minutes <= 0:
            messagebox.showerror("Timer", "Timer duration must be greater than zero.")
            return

        self.time_remaining = int(minutes * 60)
        self.timer_running = True
        self.start_btn.config(state=tk.DISABLED)
        self.select_btn.config(state=tk.DISABLED)
        self._tick_timer()

    def _tick_timer(self) -> None:
        minutes = self.time_remaining // 60
        seconds = self.time_remaining % 60
        self.timer_label_var.set(f"{minutes:02d}:{seconds:02d}")

        if self.time_remaining <= 0:
            self.timer_running = False
            self.start_btn.config(state=tk.NORMAL)
            if self.remaining_files:
                self.select_btn.config(state=tk.NORMAL)
            self.set_status("Time is up! Closing current file.")
            self.close_current_file()
            self.timer_job = None
            self._play_alarm()
            return

        self.time_remaining -= 1
        self.timer_job = self.after(1000, self._tick_timer)

    def reset_timer(self) -> None:
        if self.timer_job is not None:
            self.after_cancel(self.timer_job)
            self.timer_job = None
        self.timer_running = False
        self.time_remaining = self._minutes_to_seconds(self.minutes_var.get())
        minutes = self.time_remaining // 60
        seconds = self.time_remaining % 60
        self.timer_label_var.set(f"{minutes:02d}:{seconds:02d}")
        self.start_btn.config(state=tk.NORMAL)
        if self.remaining_files:
            self.select_btn.config(state=tk.NORMAL)

    @staticmethod
    def _minutes_to_seconds(value: str) -> int:
        try:
            minutes = float(value)
        except (TypeError, ValueError):
            minutes = 3.0
        if minutes <= 0:
            minutes = 3.0
        return int(minutes * 60)

    def _update_counter(self) -> None:
        self.counter_var.set(
            f"Selected {len(self.presented_files)} / {self.total_files}"
        )

    def _play_alarm(self) -> None:
        threading.Thread(target=self._play_alarm_async, daemon=True).start()

    def _play_alarm_async(self) -> None:
        try:
            if sys.platform == "darwin":
                sound = Path("/System/Library/Sounds/Glass.aiff")
                if shutil.which("afplay") and sound.exists():
                    subprocess.run(["afplay", str(sound)], check=False)
                    return
                subprocess.run(["osascript", "-e", "beep 3"], check=False)
                return
            if sys.platform == "win32":
                import winsound

                for _ in range(3):
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    time.sleep(0.4)
                return

            # Linux / other Unix
            player_cmd: Optional[List[str]] = None
            candidate = Path("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga")
            if shutil.which("paplay") and candidate.exists():
                player_cmd = ["paplay", str(candidate)]
            elif shutil.which("canberra-gtk-play") and candidate.exists():
                player_cmd = ["canberra-gtk-play", "--file", str(candidate)]
            else:
                candidate = Path("/usr/share/sounds/alsa/Front_Center.wav")
                if shutil.which("aplay") and candidate.exists():
                    player_cmd = ["aplay", str(candidate)]
            if player_cmd:
                subprocess.run(player_cmd, check=False)
                return
        except Exception:
            pass
        self.after(0, self._fallback_bell)

    def _fallback_bell(self, repeats: int = 5, interval_ms: int = 400) -> None:
        if repeats <= 0:
            return
        try:
            self.bell()
        except tk.TclError:
            return
        self.after(interval_ms, lambda: self._fallback_bell(repeats - 1, interval_ms))

    def set_status(self, message: str) -> None:
        self.status_var.set(message)

    def on_close(self) -> None:
        self.reset_timer()
        self.close_current_file()
        if self.extract_dir and self.extract_dir.exists():
            shutil.rmtree(self.extract_dir, ignore_errors=True)
        self.destroy()


def main() -> None:
    app = PresentationTimerApp()
    app.mainloop()


if __name__ == "__main__":
    main()
