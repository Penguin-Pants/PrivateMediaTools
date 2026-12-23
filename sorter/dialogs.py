"""Keep a local tool running while its page is open, and show its folder dialogs.

The copies in the tools are exact. After a change, run: python3 scripts/sync-design.py
"""
import os
import queue
import time


def serve(srv, seconds, busy, title, requests=None):
    """Return after this time without a request of the page, and never while busy() is true.

    requests holds one answer queue for each folder dialog to show. None: the tool has no dialogs.
    Runs on the main thread, because tkinter needs that.
    """
    def idle():
        return time.monotonic() - srv.last_ping > seconds and not busy()

    if requests is None:
        while not idle():
            time.sleep(0.1)
        return
    import tkinter
    from tkinter import filedialog

    root = tkinter.Tk()
    root.withdraw()

    def poll():
        try:
            answer = requests.get_nowait()
        except queue.Empty:
            pass
        else:
            found = ""
            try:
                root.attributes("-topmost", True)
                found = filedialog.askdirectory(parent=root, title=title, mustexist=True)
            finally:
                srv.last_ping = time.monotonic()  # the page waits while the dialog is open
                answer.put(os.path.normpath(found) if found else "")
        if idle():
            root.destroy()
            return
        root.after(100, poll)

    root.after(100, poll)
    root.mainloop()
