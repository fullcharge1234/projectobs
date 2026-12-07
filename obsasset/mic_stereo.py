import tkinter as tk
from tkinter import messagebox
from PIL import Image, ImageTk, ImageSequence

import obsws_python as obs
import sounddevice as sd
import numpy as np

import threading
import time
import os
import winsound


# =========================================================
# KONFIGURASI OBS
# =========================================================

OBS_HOST = "localhost"
OBS_PORT = 4455
OBS_PASSWORD = "pCZxjv6AiCTCW5rk"

# Nama input audio di OBS
OBS_MIC_NAME = "mic"

# Waktu sebelum peringatan OBS mute muncul
OBS_MUTE_TIMEOUT = 5.0


# =========================================================
# KONFIGURASI HOLLYLAND LARK A1
# =========================================================

# Nama perangkat audio dari hasil pengecekan sounddevice
AUDIO_DEVICE_NAME = "Microphone (8- Wireless Microphone)"

SAMPLE_RATE = 48000
CHANNELS = 2

# Pemetaan kanal stereo.
# 0 = kanal kiri
# 1 = kanal kanan
MIC1_CHANNEL = 0
MIC2_CHANNEL = 1

# Batas minimal level suara
AUDIO_THRESHOLD = 0.01

# Waktu tanpa sinyal sebelum peringatan muncul
MIC1_TIMEOUT = 10.0
MIC2_TIMEOUT = 10.0

# Konfirmasi pemulihan sinyal
RECOVERY_CONFIRM = 1.0

# Data audio dianggap segar selama 1 detik
AUDIO_FRESH_TIMEOUT = 1.0


# =========================================================
# KONFIGURASI POPUP
# =========================================================

POPUP_REAPPEAR = 2.0

GIF_PATH = r"C:\Users\beage\Desktop\peringatan.gif"
GIF_FRAME_DELAY = 100

ENABLE_ALARM = True
ALARM_FREQUENCY = 1000
ALARM_DURATION = 500


# =========================================================
# VARIABEL GLOBAL
# =========================================================

running = True

req_client = None
event_client = None
audio_stream = None

state_lock = threading.Lock()

# Status mute input OBS
obs_source_muted = False
obs_mute_since = None

# Level audio masing-masing kanal
audio_levels = [0.0, 0.0]
audio_last_update = 0.0

# Timer tidak ada sinyal
channel_silent_since = {
    1: None,
    2: None
}

# Timer pemulihan
channel_recovery_since = {
    1: None,
    2: None
}

# Peringatan aktif
active_alerts = set()

last_popup_closed = 0

# GIF
gif_frames = []
gif_index = 0

# Popup
root = None
popup = None
gif_label = None
popup_text = None

# Lock untuk melindungi data status
state_lock = threading.Lock()


# =========================================================
# FUNGSI ALARM
# =========================================================

def play_alarm():

    if not ENABLE_ALARM:
        return

    try:
        winsound.Beep(
            ALARM_FREQUENCY,
            ALARM_DURATION
        )
    except Exception:
        pass


def trigger_alarm():

    threading.Thread(
        target=play_alarm,
        daemon=True
    ).start()


# =========================================================
# EVENT OBS: STATUS MUTE INPUT
# =========================================================

def on_input_mute_state_changed(data):

    global obs_source_muted

    input_name = (
        data.get("input_name", "")
        if isinstance(data, dict)
        else getattr(data, "input_name", "")
    )

    if input_name != OBS_MIC_NAME:
        return

    muted = (
        data.get("input_muted", False)
        if isinstance(data, dict)
        else getattr(data, "input_muted", False)
    )

    with state_lock:
        obs_source_muted = bool(muted)

    print(
        "[OBS]",
        "MIC MUTE" if muted else "MIC UNMUTE"
    )


# =========================================================
# AUDIO CALLBACK
# =========================================================

def audio_callback(indata, frames, timing, status):

    global audio_levels
    global audio_last_update

    if status:
        print("[AUDIO STATUS]", status)

    # Hitung RMS masing-masing kanal
    left = indata[:, 0]
    right = indata[:, 1]

    level_left = float(
        np.sqrt(np.mean(left ** 2))
    )

    level_right = float(
        np.sqrt(np.mean(right ** 2))
    )

    with state_lock:

        audio_levels = [
            level_left,
            level_right
        ]

        audio_last_update = time.monotonic()


# =========================================================
# CARI PERANGKAT AUDIO
# =========================================================

def find_audio_device():

    devices = sd.query_devices()

    print("\n=== PERANGKAT AUDIO ===")

    for index, device in enumerate(devices):

        if device["max_input_channels"] > 0:

            print(
                index,
                device["name"],
                "Channels:",
                device["max_input_channels"]
            )

    # Cari berdasarkan nama perangkat
    for index, device in enumerate(devices):

        if AUDIO_DEVICE_NAME.lower() in device["name"].lower():

            if device["max_input_channels"] >= 2:

                print(
                    "\nPerangkat ditemukan:",
                    device["name"]
                )

                print("Device ID:", index)

                return index

    raise RuntimeError(
        "Perangkat LARK A1 tidak ditemukan "
        "atau tidak mendukung 2 kanal input.\n"
        "Periksa AUDIO_DEVICE_NAME."
    )


# =========================================================
# MEMULAI AUDIO STREAM
# =========================================================

def start_audio_monitor():

    global audio_stream

    device_id = find_audio_device()

    audio_stream = sd.InputStream(
        device=device_id,
        channels=CHANNELS,
        samplerate=SAMPLE_RATE,
        dtype="float32",
        callback=audio_callback,
        blocksize=1024
    )

    audio_stream.start()

    print("[AUDIO] Monitoring LARK A1 aktif.")


# =========================================================
# KONEKSI OBS
# =========================================================

def connect_obs():

    global req_client
    global event_client
    global obs_source_muted

    req_client = obs.ReqClient(
        host=OBS_HOST,
        port=OBS_PORT,
        password=OBS_PASSWORD,
        timeout=3
    )

    # Ambil status mute awal
    response = req_client.get_input_mute(
        OBS_MIC_NAME
    )

    with state_lock:
        obs_source_muted = bool(
            response.input_muted
        )

    event_client = obs.EventClient(
        host=OBS_HOST,
        port=OBS_PORT,
        password=OBS_PASSWORD,
        subs=obs.Subs.ALL
    )

    event_client.callback.register(
        on_input_mute_state_changed
    )

    print("[OBS] Berhasil terhubung.")


# =========================================================
# MEMUAT GIF
# =========================================================

def load_gif():

    global gif_frames

    if not os.path.exists(GIF_PATH):

        print("[GIF] File tidak ditemukan:", GIF_PATH)
        return False

    try:

        image = Image.open(GIF_PATH)

        gif_frames = []

        for frame in ImageSequence.Iterator(image):

            frame = frame.convert("RGBA")

            gif_frames.append(
                ImageTk.PhotoImage(frame)
            )

        print("[GIF] Berhasil dimuat.")

        return True

    except Exception as error:

        print("[GIF ERROR]", error)

        return False


# =========================================================
# ANIMASI GIF
# =========================================================

def animate_gif():

    global gif_index

    if popup is None:
        return

    try:
        if not popup.winfo_exists():
            return
    except tk.TclError:
        return

    if not gif_frames:
        return

    gif_label.configure(
        image=gif_frames[gif_index]
    )

    gif_index = (
        gif_index + 1
    ) % len(gif_frames)

    popup.after(
        GIF_FRAME_DELAY,
        animate_gif
    )


# =========================================================
# TEKS PERINGATAN
# =========================================================

def get_alert_text():

    messages = []

    if "MIC1" in active_alerts:

        messages.append(
            "MIC 1 TIDAK ADA SINYAL!"
        )

    if "MIC2" in active_alerts:

        messages.append(
            "MIC 2 TIDAK ADA SINYAL!"
        )

    if "OBS_MUTE" in active_alerts:

        messages.append(
            "INPUT MIC OBS DI-MUTE!"
        )

    return "\n".join(messages)


# =========================================================
# MEMPERBARUI POPUP
# =========================================================

def update_popup():

    global popup
    global popup_text
    global gif_label
    global gif_index

    if not active_alerts:

        if popup is not None:

            close_popup()

        return

    # Popup sudah ada: perbarui teksnya
    if popup is not None:

        try:
            if popup.winfo_exists():

                popup_text.configure(
                    text=get_alert_text()
                )

                return

        except tk.TclError:
            pass

    # Popup belum ada
    if time.monotonic() - last_popup_closed < POPUP_REAPPEAR:
        return

    show_popup()


# =========================================================
# MENAMPILKAN POPUP
# =========================================================

def show_popup():

    global popup
    global popup_text
    global gif_label
    global gif_index

    gif_index = 0

    popup = tk.Toplevel(root)

    popup.title("OBS MIC WARNING")
    popup.attributes("-topmost", True)
    popup.resizable(False, False)

    popup.geometry("450x380")

    popup.update_idletasks()

    width = 450
    height = 380

    x = (
        popup.winfo_screenwidth() - width
    ) // 2

    y = (
        popup.winfo_screenheight() - height
    ) // 2

    popup.geometry(
        f"{width}x{height}+{x}+{y}"
    )

    popup.protocol(
        "WM_DELETE_WINDOW",
        close_popup
    )

    popup_text = tk.Label(
        popup,
        text=get_alert_text(),
        font=("Arial", 16, "bold"),
        fg="red",
        justify="center"
    )

    popup_text.pack(pady=15)

    gif_label = tk.Label(popup)

    gif_label.pack(pady=5)

    if gif_frames:

        animate_gif()

    else:

        gif_label.configure(
            text="MIC WARNING",
            font=("Arial", 24, "bold")
        )

    tk.Button(
        popup,
        text="TUTUP",
        width=15,
        font=("Arial", 11, "bold"),
        command=close_popup
    ).pack(pady=15)

    print("[POPUP]", get_alert_text())

    trigger_alarm()


# =========================================================
# MENUTUP POPUP
# =========================================================

def close_popup():

    global popup
    global popup_text
    global gif_label
    global last_popup_closed

    if popup is not None:

        try:
            popup.destroy()
        except tk.TclError:
            pass

    popup = None
    popup_text = None
    gif_label = None

    last_popup_closed = time.monotonic()


# =========================================================
# MONITORING MASING-MASING MIC
# =========================================================

def check_channel(
    mic_number,
    channel_index,
    timeout,
    levels,
    audio_fresh,
    now
):

    level = levels[channel_index]

    alert_name = f"MIC{mic_number}"

    if not audio_fresh:

        return

    # Sinyal audio terdeteksi
    if level >= AUDIO_THRESHOLD:

        channel_silent_since[mic_number] = None

        if channel_recovery_since[mic_number] is None:

            channel_recovery_since[mic_number] = now

        if (
            now - channel_recovery_since[mic_number]
            >= RECOVERY_CONFIRM
        ):

            if alert_name in active_alerts:

                active_alerts.discard(alert_name)

                print(
                    f"[RECOVERY] MIC {mic_number} kembali aktif."
                )

        return

    # Tidak ada sinyal audio
    channel_recovery_since[mic_number] = None

    if channel_silent_since[mic_number] is None:

        channel_silent_since[mic_number] = now

    silent_duration = (
        now - channel_silent_since[mic_number]
    )

    if silent_duration >= timeout:

        if alert_name not in active_alerts:

            active_alerts.add(alert_name)

            print(
                f"[WARNING] MIC {mic_number} tidak ada sinyal."
            )


# =========================================================
# MONITORING UTAMA
# =========================================================

def monitor_mic():

    global obs_mute_since

    if not running:
        return

    now = time.monotonic()

    with state_lock:

        muted = obs_source_muted

        levels = list(audio_levels)

        audio_time = audio_last_update

    audio_fresh = (
        audio_time > 0
        and now - audio_time < AUDIO_FRESH_TIMEOUT
    )

    # -----------------------------------------------------
    # 1. MUTE INPUT OBS
    # -----------------------------------------------------

    if muted:

        if obs_mute_since is None:

            obs_mute_since = now

        if now - obs_mute_since >= OBS_MUTE_TIMEOUT:

            if "OBS_MUTE" not in active_alerts:

                active_alerts.add("OBS_MUTE")

                print("[WARNING] INPUT OBS DI-MUTE.")

    else:

        obs_mute_since = None

        if "OBS_MUTE" in active_alerts:

            active_alerts.discard("OBS_MUTE")

            print("[RECOVERY] INPUT OBS UNMUTE.")

    # -----------------------------------------------------
    # 2. MONITOR MIC 1
    # -----------------------------------------------------

    check_channel(
        mic_number=1,
        channel_index=MIC1_CHANNEL,
        timeout=MIC1_TIMEOUT,
        levels=levels,
        audio_fresh=audio_fresh,
        now=now
    )

    # -----------------------------------------------------
    # 3. MONITOR MIC 2
    # -----------------------------------------------------

    check_channel(
        mic_number=2,
        channel_index=MIC2_CHANNEL,
        timeout=MIC2_TIMEOUT,
        levels=levels,
        audio_fresh=audio_fresh,
        now=now
    )

    # -----------------------------------------------------
    # 4. UPDATE POPUP
    # -----------------------------------------------------

    update_popup()

    # -----------------------------------------------------
    # 5. STATUS TERMINAL
    # -----------------------------------------------------

    if audio_fresh:

        print(
            f"\rMIC 1: {levels[MIC1_CHANNEL]:.5f} | "
            f"MIC 2: {levels[MIC2_CHANNEL]:.5f} ",
            end=""
        )

    root.after(
        100,
        monitor_mic
    )


# =========================================================
# SHUTDOWN
# =========================================================

def shutdown():

    global running

    running = False

    print("\nMenghentikan monitoring...")

    try:

        if audio_stream is not None:

            audio_stream.stop()
            audio_stream.close()

    except Exception:
        pass

    try:

        if event_client is not None:
            event_client.disconnect()

    except Exception:
        pass

    try:

        if req_client is not None:
            req_client.disconnect()

    except Exception:
        pass

    root.destroy()


# =========================================================
# PROGRAM UTAMA
# =========================================================

root = tk.Tk()

root.withdraw()

root.title("OBS Mic Monitor - LARK A1")

try:

    connect_obs()

    start_audio_monitor()

except Exception as error:

    messagebox.showerror(
        "Gagal Memulai Monitoring",
        str(error)
    )

    try:
        if event_client is not None:
            event_client.disconnect()
    except Exception:
        pass

    root.destroy()

    raise SystemExit


load_gif()

root.deiconify()

root.geometry("330x130")
root.resizable(False, False)

tk.Label(
    root,
    text="OBS MIC MONITOR",
    font=("Arial", 14, "bold"),
    fg="green"
).pack(pady=8)

tk.Label(
    root,
    text="HOLLYLAND LARK A1 - DUAL MIC",
    font=("Arial", 9)
).pack()

tk.Button(
    root,
    text="KELUAR",
    width=15,
    command=shutdown
).pack(pady=10)

root.protocol(
    "WM_DELETE_WINDOW",
    shutdown
)

print("\n================================")
print("OBS MIC MONITOR AKTIF")
print("HOLLYLAND LARK A1 DUAL MIC")
print("================================")

root.after(
    100,
    monitor_mic
)

root.mainloop()