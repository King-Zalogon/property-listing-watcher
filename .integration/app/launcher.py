"""Double-click launcher: start the local web UI and open the browser.

Started by start_watcher.bat (which selects the property-watcher conda env's
python). Runs the dev server single-process (--noreload) so the in-page
"Shut down" button can stop it cleanly, waits until the port is actually
listening before opening the browser, and tears the server down without leaving
orphans when the window is closed or Ctrl+C is pressed.
"""
import os
import socket
import subprocess
import sys
import time
import webbrowser

HOST, PORT = "127.0.0.1", 8000
URL = f"http://{HOST}:{PORT}/"


def is_listening():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def main():
    here = os.path.dirname(os.path.abspath(__file__))

    if is_listening():
        print(f"Something is already listening on {HOST}:{PORT}.")
        print(f"If it's Property Watcher, just open {URL} in your browser.")
        print("Otherwise stop that process first, then run this launcher again.")
        input("\nPress Enter to close...")
        return 1

    print("Starting Property Watcher...")
    proc = subprocess.Popen(
        [sys.executable, "manage.py", "runserver", "--noreload", f"{HOST}:{PORT}"],
        cwd=here,
    )

    for _ in range(60):  # up to ~30s
        if proc.poll() is not None:
            print("\nServer exited during startup. See the messages above.")
            input("Press Enter to close...")
            return proc.returncode or 1
        if is_listening():
            break
        time.sleep(0.5)
    else:
        print("\nServer did not become ready in time; stopping it.")
        proc.terminate()
        input("Press Enter to close...")
        return 1

    print(f"Ready. Opening {URL}")
    webbrowser.open(URL)
    print("\nProperty Watcher is running.")
    print("  - Stop it with the 'Shut down' link in the web page, OR")
    print("  - close this window / press Ctrl+C here.")
    try:
        proc.wait()
    except KeyboardInterrupt:
        print("\nStopping server...")
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    print("Stopped. You can close this window.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
