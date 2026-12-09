import obsws_python as obs
import tkinter as tk
import winsound
import threading
import time
import os
import queue
import logging
import sys

# ============================================================
# 1. KONFIGURASI
# ============================================================

OBS_HOST = "localhost"
OBS_PORT = 4455
OBS_PASSWORD = "6FYpIJwpAhVAjtDL"

# Nama input microphone di OBS
MIC_NAME = "mic"

# Lokasi GIF peringatan
GIF_PATH = r"C:\Users\beage\Desktop\peringatan.gif"

# Deteksi suara
TIMEOUT = 10.0
AUDIO_THRESHOLD = 0.01

# Waktu konfirmasi mic kembali normal
RECOVERY_CONFIRM = 0.5

# Waktu popup muncul kembali setelah ditutup
REAPPEAR_INTERVAL = 2.0

# Deteksi mute OBS
MUTE_TIMEOUT = 5.0
MUTE_REAPPEAR_INTERVAL = 5.0

# Interval pemeriksaan
CHECK_INTERVAL = 0.1

# Animasi GIF
FRAME_DELAY_MS = 100

# Alarm
ALARM_INTERVAL = 1.5

# Ukuran popup
POPUP_GEOMETRY = "900x900"


# ============================================================
# 2. LOGGING
# ============================================================

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "monitor_mic.log")

logging.basicConfig(
    filename=LOG_PATH,
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    encoding="utf-8"
)

def log(message):
    logging.info(message)


# ============================================================
# 3. VARIABEL GLOBAL
# ============================================================

event_queue = queue.Queue()
state_lock = threading.Lock()

running = True

streaming = False
muted = False

last_audio_time = time.monotonic()

# Variabel GUI
root = None
popup_window = None
gif_label = None
message_label = None

gif_frames = 0
gif_index = 0
gif_image = None

popup_open = False
alert_reason = None
next_popup_time = 0

last_alarm_time = 0

req_client = None
event_client = None


# ============================================================
# 4. FUNGSI MEMBACA DATA OBS
# ============================================================

def get_value(data, *names, default=None):
    """Membaca atribut dari object maupun dictionary."""

    for name in names:
        if isinstance(data, dict):
            if name in data:
                return data[name]

        if hasattr(data, name):
            return getattr(data, name)

    return default


def get_peak(value):
    """Mengambil nilai audio terbesar dari data bertingkat."""

    if isinstance(value, (int, float)):
        return abs(float(value))

    if isinstance(value, (list, tuple)):
        values = [get_peak(item) for item in value]
        return max(values, default=0.0)

    return 0.0


def process_meter_item(item):
    """Memproses satu data meter microphone."""

    global last_audio_time

    name = get_value(
        item,
        "input_name",
        "inputName"
    )

    levels = get_value(
        item,
        "input_levels_mul",
        "inputLevelsMul"
    )

    if name != MIC_NAME or levels is None:
        return

    peak = get_peak(levels)

    if peak >= AUDIO_THRESHOLD:
        with state_lock:
            if streaming and not muted:
                last_audio_time = time.monotonic()


# ============================================================
# 5. CALLBACK OBS WEBSOCKET
# ============================================================

def on_input_volume_meters(data):
    """Menerima perubahan level audio dari OBS."""

    inputs = get_value(data, "inputs")

    if inputs is not None:
        for item in inputs:
            process_meter_item(item)
    else:
        process_meter_item(data)


def on_input_mute_state_changed(data):
    """Mendeteksi tombol mute pada mixer OBS."""

    name = get_value(
        data,
        "input_name",
        "inputName"
    )

    if name != MIC_NAME:
        return

    is_muted = get_value(
        data,
        "input_muted",
        "inputMuted"
    )

    if is_muted is None:
        return

    event_queue.put(("mute", bool(is_muted)))

    log(
        f"Status mute berubah: {MIC_NAME} = {is_muted}"
    )


def on_stream_state_changed(data):
    """Mendeteksi Start Streaming dan Stop Streaming."""

    active = get_value(
        data,
        "output_active",
        "outputActive"
    )

    if active is None:
        state = str(
            get_value(
                data,
                "output_state",
                "outputState",
                default=""
            )
        ).upper()

        if "STARTED" in state or "RECONNECTED" in state:
            active = True
        elif "STOPPED" in state:
            active = False

    if active is not None:
        event_queue.put(("stream", bool(active)))

        log(
            f"Status streaming berubah: {active}"
        )


# ============================================================
# 6. KONEKSI OBS
# ============================================================

def connect_obs():

    global req_client, event_client
    global streaming, muted, last_audio_time

    try:
        log("Menghubungkan ke OBS...")

        req_client = obs.ReqClient(
            host=OBS_HOST,
            port=OBS_PORT,
            password=OBS_PASSWORD,
            timeout=5
        )

        # Ambil status streaming saat program dimulai
        stream_status = req_client.get_stream_status()

        initial_streaming = bool(
            getattr(stream_status, "output_active", False)
        )

        # Ambil status mute awal
        mute_status = req_client.get_input_mute(MIC_NAME)

        initial_muted = bool(
            getattr(mute_status, "input_muted", False)
        )

        with state_lock:
            streaming = initial_streaming
            muted = initial_muted
            last_audio_time = time.monotonic()

        # EventClient menerima event OBS
        event_client = obs.EventClient(
            host=OBS_HOST,
            port=OBS_PORT,
            password=OBS_PASSWORD,
            subs=obs.Subs.ALL
        )

        event_client.callback.register(
            [
                on_input_volume_meters,
                on_input_mute_state_changed,
                on_stream_state_changed
            ]
        )

        log("Berhasil terhubung ke OBS.")
        log(f"Streaming awal: {initial_streaming}")
        log(f"Mute awal: {initial_muted}")

        return True

    except Exception:
        logging.exception("Gagal menghubungkan ke OBS.")
        return False


# ============================================================
# 7. HITUNG FRAME GIF
# ============================================================

def count_gif_frames():

    global gif_frames

    if not os.path.exists(GIF_PATH):
        log("File GIF tidak ditemukan.")
        return 0

    count = 0

    try:
        while count < 1000:
            image = tk.PhotoImage(
                file=GIF_PATH,
                format=f"gif -index {count}"
            )

            del image
            count += 1

    except tk.TclError:
        pass

    gif_frames = count

    log(f"Jumlah frame GIF: {gif_frames}")

    return gif_frames


# ============================================================
# 8. POPUP PERINGATAN
# ============================================================

def close_popup(manual=False):

    global popup_window
    global gif_label, message_label
    global popup_open, next_popup_time

    if popup_window is not None:
        try:
            popup_window.destroy()
        except tk.TclError:
            pass

    popup_window = None
    gif_label = None
    message_label = None
    popup_open = False

    if manual and alert_reason is not None:
        interval = (
            MUTE_REAPPEAR_INTERVAL
            if alert_reason == "MUTE"
            else REAPPEAR_INTERVAL
        )

        next_popup_time = (
            time.monotonic() + interval
        )


def show_popup(reason):

    global popup_window
    global gif_label, message_label
    global popup_open, gif_index
    global gif_image, last_alarm_time

    if not running:
        return

    if not streaming:
        return

    if popup_open:
        return

    popup_window = tk.Toplevel(root)

    popup_window.title("MICROPHONE WARNING")
    popup_window.geometry(POPUP_GEOMETRY)
    popup_window.resizable(True, True)
    popup_window.attributes("-topmost", True)

    popup_window.protocol(
        "WM_DELETE_WINDOW",
        lambda: close_popup(manual=True)
    )

    if reason == "MUTE":
        title = "MICROPHONE MUTED"
        color = "red"

    else:
        title = "MICROPHONE NO AUDIO"
        color = "orange"

    message_label = tk.Label(
        popup_window,
        text=title,
        font=("Arial", 24, "bold"),
        fg=color
    )

    message_label.pack(pady=15)

    gif_label = tk.Label(popup_window)
    gif_label.pack(expand=True, fill="both")

    close_button = tk.Button(
        popup_window,
        text="TUTUP",
        font=("Arial", 14, "bold"),
        command=lambda: close_popup(manual=True)
    )

    close_button.pack(pady=20)

    gif_index = 0
    gif_image = None

    popup_open = True
    last_alarm_time = 0

    animate_gif()

    log(f"Popup ditampilkan: {reason}")


# ============================================================
# 9. ANIMASI GIF
# ============================================================

def animate_gif():

    global gif_index, gif_image

    if not popup_open or popup_window is None:
        return

    if gif_frames <= 0:
        return

    try:
        gif_image = tk.PhotoImage(
            file=GIF_PATH,
            format=f"gif -index {gif_index}"
        )

        gif_label.configure(image=gif_image)

        gif_index += 1

        if gif_index >= gif_frames:
            gif_index = 0

        popup_window.after(
            FRAME_DELAY_MS,
            animate_gif
        )

    except tk.TclError:
        log("Terjadi kesalahan saat animasi GIF.")


# ============================================================
# 10. ALARM SUARA
# ============================================================

def alarm_tick():

    global last_alarm_time

    if not popup_open:
        return

    now = time.monotonic()

    if now - last_alarm_time >= ALARM_INTERVAL:

        try:
            winsound.MessageBeep(
                winsound.MB_ICONEXCLAMATION
            )
        except Exception:
            logging.exception("Gagal memainkan alarm.")

        last_alarm_time = now


# ============================================================
# 11. RESET STATUS
# ============================================================

def reset_monitor():

    global alert_reason, next_popup_time
    global popup_open

    alert_reason = None
    next_popup_time = 0

    if popup_open:
        close_popup()


# ============================================================
# 12. PEMERIKSAAN STATUS STREAMING DAN MIC
# ============================================================

def monitor_tick():

    global streaming, muted
    global last_audio_time
    global alert_reason, next_popup_time

    if not running:
        return

    # --------------------------------------------------------
    # Terima event dari OBS
    # --------------------------------------------------------

    while True:

        try:
            event, value = event_queue.get_nowait()

        except queue.Empty:
            break

        if event == "stream":

            if value != streaming:

                streaming = value

                reset_monitor()

                with state_lock:
                    last_audio_time = time.monotonic()

                if streaming:
                    with state_lock:
                        mute_snapshot = muted

                    if mute_snapshot:
                        mute_since = time.monotonic()
                    else:
                        mute_since = None

                    log("STREAMING DIMULAI.")

                else:
                    mute_since = None
                    log("STREAMING DIHENTIKAN.")

        elif event == "mute":

            if value != muted:

                muted = value

                if streaming:
                    if muted:
                        mute_since = time.monotonic()
                    else:
                        mute_since = None

                        with state_lock:
                            last_audio_time = time.monotonic()

                log(f"Status mic mute: {muted}")

    # --------------------------------------------------------
    # Jika tidak streaming, jangan monitor microphone
    # --------------------------------------------------------

    if not streaming:

        if alert_reason is not None or popup_open:
            reset_monitor()

        root.after(
            int(CHECK_INTERVAL * 1000),
            monitor_tick
        )

        return

    # --------------------------------------------------------
    # Deteksi mute dan tidak ada suara
    # --------------------------------------------------------

    now = time.monotonic()

    desired_reason = None

    if muted:

        if mute_since is None:
            mute_since = now

        if now - mute_since >= MUTE_TIMEOUT:
            desired_reason = "MUTE"

    else:

        mute_since = None

        with state_lock:
            audio_elapsed = now - last_audio_time

        if audio_elapsed >= TIMEOUT:
            desired_reason = "NO_AUDIO"

    # --------------------------------------------------------
    # Perubahan jenis peringatan
    # --------------------------------------------------------

    if desired_reason != alert_reason:

        alert_reason = desired_reason

        if popup_open:
            close_popup()

        if desired_reason is not None:
            next_popup_time = now

    # --------------------------------------------------------
    # Tampilkan popup
    # --------------------------------------------------------

    if alert_reason is not None:

        if not popup_open and now >= next_popup_time:

            show_popup(alert_reason)

            interval = (
                MUTE_REAPPEAR_INTERVAL
                if alert_reason == "MUTE"
                else REAPPEAR_INTERVAL
            )

            next_popup_time = now + interval

    else:

        if popup_open:
            close_popup()

    # --------------------------------------------------------
    # Alarm
    # --------------------------------------------------------

    alarm_tick()

    root.after(
        int(CHECK_INTERVAL * 1000),
        monitor_tick
    )


# ============================================================
# 13. SHUTDOWN
# ============================================================

def shutdown():

    global running

    running = False

    log("Program dihentikan.")

    try:
        close_popup()
    except Exception:
        pass

    try:
        if event_client is not None:
            event_client.disconnect()
    except Exception:
        logging.exception("Gagal memutus EventClient.")

    try:
        if req_client is not None:
            req_client.disconnect()
    except Exception:
        logging.exception("Gagal memutus ReqClient.")

    root.destroy()


# ============================================================
# 14. PROGRAM UTAMA
# ============================================================

def main():

    global root

    root = tk.Tk()

    root.withdraw()

    root.title("OBS MIC MONITOR")

    # Hubungkan ke OBS
    if not connect_obs():

        log(
            "Program tidak dapat berjalan karena koneksi OBS gagal."
        )

        root.destroy()
        return

    # Hitung frame GIF
    count_gif_frames()

    log("OBS MIC MONITOR AKTIF.")
    log("Menunggu status streaming OBS...")

    root.protocol(
        "WM_DELETE_WINDOW",
        shutdown
    )

    # Mulai pemeriksaan
    root.after(100, monitor_tick)

    root.mainloop()


if __name__ == "__main__":

    try:
        main()

    except Exception:
        logging.exception("Kesalahan fatal pada program.")
