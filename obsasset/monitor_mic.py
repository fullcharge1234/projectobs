import obsws_python as obs
import tkinter as tk
import winsound
import threading
import time
import os
import queue
import signal
import gc

# ==================================================
# 1. KONFIGURASI
# ==================================================

OBS_HOST = "localhost"
OBS_PORT = 4455
OBS_PASSWORD = "6FYpIJwpAhVAjtDL" #sesuaikan dengan password websocket kalian

# Nama input microphone di OBS
MIC_NAME = "mic" #sesuaikan dengan nama mic kalian

# Lokasi GIF peringatan
GIF_PATH = r"C:\Users\beage\Desktop\peringatan.gif" sesuaikan dengan path gif kalian

# Pengaturan deteksi audio
TIMEOUT = 20
AUDIO_THRESHOLD = 0.01
RECOVERY_CONFIRM = 0.5

# Pengaturan deteksi mute OBS
MUTE_TIMEOUT = 2.0

# Jeda kemunculan popup
REAPPEAR_INTERVAL = 3.0
MUTE_REAPPEAR_INTERVAL = 5.0

# Interval pemeriksaan monitoring
CHECK_INTERVAL = 0.1

# Kecepatan animasi GIF
FRAME_DELAY_MS = 100


# ==================================================
# 2. STATUS SISTEM
# ==================================================

last_audio_time = time.monotonic()
stable_since = None

# Status mute OBS
mute_active = False
mute_since = None

# Status peringatan
alert_active = False
alert_reason = None

popup_visible = False
next_popup_time = 0

root = None
popup_window = None
gif_label = None

popup_title_label = None
popup_message_label = None
popup_detail_label = None

event_client = None

gif_frame_count = 0
current_gif_index = 0

lock = threading.Lock()
ui_queue = queue.Queue()

stop_event = threading.Event()
shutdown_requested = threading.Event()

shutdown_done = False


# ==================================================
# 3. FUNGSI MEMBACA DATA OBS
# ==================================================

def get_value(obj, key, default=None):

    if isinstance(obj, dict):
        return obj.get(key, default)

    return getattr(obj, key, default)


def get_peak(value):

    peak = 0.0

    if isinstance(value, (list, tuple)):

        for item in value:
            peak = max(peak, get_peak(item))

    else:

        try:
            peak = abs(float(value))

        except (ValueError, TypeError):
            pass

    return peak


# ==================================================
# 4. MEMBACA VOLUME MICROPHONE OBS
# ==================================================

def on_input_volume_meters(data):

    global last_audio_time
    global stable_since

    try:

        inputs = get_value(data, "inputs", [])

        for item in inputs:

            input_name = get_value(
                item,
                "input_name",
                get_value(item, "inputName", "")
            )

            if str(input_name).casefold() != MIC_NAME.casefold():
                continue

            levels = get_value(
                item,
                "input_levels_mul",
                get_value(item, "inputLevelsMul", [])
            )

            peak = get_peak(levels)
            now = time.monotonic()

            with lock:

                if peak > AUDIO_THRESHOLD:

                    last_audio_time = now

                    if stable_since is None:
                        stable_since = now

                else:

                    stable_since = None

            return

    except Exception as error:

        print("ERROR MEMBACA AUDIO:", error)


# ==================================================
# 5. MEMBACA STATUS MUTE OBS
# ==================================================

def on_input_mute_state_changed(data):

    global mute_active
    global mute_since
    global last_audio_time
    global stable_since

    try:

        input_name = get_value(
            data,
            "input_name",
            get_value(data, "inputName", "")
        )

        if str(input_name).casefold() != MIC_NAME.casefold():
            return

        muted = get_value(
            data,
            "input_muted",
            get_value(data, "inputMuted", False)
        )

        now = time.monotonic()

        with lock:

            mute_active = bool(muted)

            if mute_active:
                mute_since = now
            else:
                mute_since = None

            last_audio_time = now
            stable_since = None

        if muted:
            print("\nMICROPHONE DI-MUTE - MULAI HITUNG 2 DETIK")

        else:
            print("\nMICROPHONE DI-UNMUTE")

    except Exception as error:

        print("ERROR MEMBACA STATUS MUTE:", error)


# ==================================================
# 6. MEMBACA JUMLAH FRAME GIF
# TANPA MEMUAT SELURUH FRAME KE RAM
# ==================================================

def skip_gif_sub_blocks(data, position):

    while True:

        if position >= len(data):
            raise ValueError("Struktur GIF tidak lengkap")

        block_size = data[position]
        position += 1

        if block_size == 0:
            break

        position += block_size

        if position > len(data):
            raise ValueError("Data GIF rusak")

    return position


def count_gif_frames(path):

    with open(path, "rb") as file:
        data = file.read()

    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("File bukan GIF yang valid")

    if len(data) < 13:
        raise ValueError("File GIF terlalu pendek")

    packed = data[10]
    position = 13

    # Global Color Table
    if packed & 0x80:

        color_table_size = 3 * (
            2 ** ((packed & 0x07) + 1)
        )

        position += color_table_size

    frame_count = 0

    while position < len(data):

        block_type = data[position]

        # GIF selesai
        if block_type == 0x3B:
            break

        # Extension block
        elif block_type == 0x21:

            position += 2

            position = skip_gif_sub_blocks(
                data, position
            )

        # Image descriptor / frame
        elif block_type == 0x2C:

            if position + 10 > len(data):
                raise ValueError("Image descriptor rusak")

            image_packed = data[position + 9]

            position += 10

            # Local Color Table
            if image_packed & 0x80:

                local_size = 3 * (
                    2 ** ((image_packed & 0x07) + 1)
                )

                position += local_size

            # LZW minimum code size
            position += 1

            # Data gambar
            position = skip_gif_sub_blocks(
                data, position
            )

            frame_count += 1

        else:

            raise ValueError(
                f"Struktur GIF tidak dikenal pada posisi {position}"
            )

    return frame_count


# ==================================================
# 7. MEMUAT GIF
# ==================================================

def load_gif():

    global gif_frame_count

    print("\nMEMERIKSA FILE GIF...")

    if not os.path.isfile(GIF_PATH):

        print("ERROR: FILE GIF TIDAK DITEMUKAN!")
        print("Lokasi:", GIF_PATH)

        return False

    try:

        file_size = os.path.getsize(GIF_PATH)
        size_mb = file_size / (1024 * 1024)

        print(f"Ukuran GIF: {size_mb:.2f} MB")
        print("MENGHITUNG JUMLAH FRAME...")

        gif_frame_count = count_gif_frames(GIF_PATH)

        if gif_frame_count <= 0:
            raise ValueError("GIF tidak memiliki frame")

        print("GIF BERHASIL DIPERIKSA!")
        print("Jumlah frame:", gif_frame_count)
        print("Mode pemuatan: SATU FRAME BERGANTIAN")

        return True

    except Exception as error:

        print("GAGAL MEMBACA GIF:", error)

        return False


# ==================================================
# 8. MEMUAT SATU FRAME GIF
# ==================================================

def get_gif_frame(index):

    try:

        frame = tk.PhotoImage(
            file=GIF_PATH,
            format=f"gif -index {index}"
        )

        return frame

    except tk.TclError as error:

        print(f"ERROR MEMUAT FRAME {index}:", error)

        return None


# ==================================================
# 9. ANIMASI GIF
# ==================================================

def animate_gif(index=0, window=None, label=None):

    global current_gif_index

    if stop_event.is_set():
        return

    if window is None or label is None:
        return

    try:

        if not window.winfo_exists():
            return

        with lock:
            active = alert_active

        if not active:
            return

        if index >= gif_frame_count:
            index = 0

        frame = get_gif_frame(index)

        if frame is None:
            return

        label.configure(image=frame)
        label.image = frame

        current_gif_index = index

        next_index = index + 1

        window.after(
            FRAME_DELAY_MS,
            lambda: animate_gif(
                next_index,
                window,
                label
            )
        )

    except tk.TclError:
        return


# ==================================================
# 10. MENGATUR PESAN POPUP
# ==================================================

def update_popup_text():

    global popup_title_label
    global popup_message_label
    global popup_detail_label

    if popup_window is None:
        return

    try:

        if not popup_window.winfo_exists():
            return

        with lock:
            reason = alert_reason

        if reason == "mute":

            popup_title_label.configure(
                text="MICROPHONE DI-MUTE!",
                fg="red"
            )

            popup_message_label.configure(
                text="MICROPHONE SEDANG DI-MUTE DI OBS!"
            )

            popup_detail_label.configure(
                text="Silakan tekan tombol mute di OBS untuk mengaktifkan mic."
            )

        else:

            popup_title_label.configure(
                text="PERINGATAN!",
                fg="red"
            )

            popup_message_label.configure(
                text="MICROPHONE TIDAK TERDETEKSI!"
            )

            popup_detail_label.configure(
                text=f"Tidak ada aktivitas suara selama {TIMEOUT} detik. Periksa microphone OBS!"
            )

    except tk.TclError:
        pass


# ==================================================
# 11. SHOW POPUP + GIF
# ==================================================

def show_popup():

    global popup_window
    global popup_visible
    global current_gif_index
    global gif_label

    global popup_title_label
    global popup_message_label
    global popup_detail_label

    with lock:

        if not alert_active:
            return

    if popup_window is not None:

        try:

            if popup_window.winfo_exists():
                update_popup_text()
                return

        except tk.TclError:
            popup_window = None

    window = tk.Toplevel(root)

    popup_window = window

    window.title("OBS - MICROPHONE ALERT")
    window.geometry("900x900")
    window.resizable(False, False)
    window.attributes("-topmost", True)

    # JUDUL
    popup_title_label = tk.Label(
        window,
        text="PERINGATAN!",
        font=("Arial", 40, "bold"),
        fg="red"
    )

    popup_title_label.pack(pady=(15, 5))

    # PESAN UTAMA
    popup_message_label = tk.Label(
        window,
        text="",
        font=("Arial", 16, "bold")
    )

    popup_message_label.pack(pady=5)

    # PESAN DETAIL
    popup_detail_label = tk.Label(
        window,
        text="",
        font=("Arial", 11),
        wraplength=800
    )

    popup_detail_label.pack(pady=5)

    update_popup_text()

    # AREA GIF
    video_frame = tk.Frame(
        window,
        bg="black",
        bd=2,
        relief="solid"
    )

    video_frame.pack(
        padx=15,
        pady=10
    )

    video_label = tk.Label(
        video_frame,
        bg="black",
        width=340,
        height=600
    )

    video_label.pack()

    gif_label = video_label

    current_gif_index = 0

    if gif_frame_count > 0:

        animate_gif(
            0,
            window,
            video_label
        )

    else:

        video_label.configure(
            text="ANIMASI GIF TIDAK TERSEDIA",
            fg="white"
        )

    # MENUTUP POPUP
    def close_popup():

        global popup_window
        global popup_visible
        global next_popup_time

        with lock:

            popup_visible = False

            if alert_reason == "mute":
                interval = MUTE_REAPPEAR_INTERVAL
            else:
                interval = REAPPEAR_INTERVAL

            next_popup_time = (
                time.monotonic() + interval
            )

        try:

            video_label.configure(image="")
            video_label.image = None

            window.destroy()

        except tk.TclError:
            pass

        popup_window = None

        print(
            f"POPUP DITUTUP - MUNCUL KEMBALI DALAM {interval} DETIK JIKA MASALAH BELUM SELESAI"
        )

    tk.Button(
        window,
        text="TUTUP",
        font=("Arial", 12, "bold"),
        width=18,
        command=close_popup
    ).pack(pady=15)

    window.protocol(
        "WM_DELETE_WINDOW",
        close_popup
    )

    # ALARM
    def alarm():

        try:

            if not window.winfo_exists():
                return

            with lock:
                active = alert_active

            if active:

                winsound.MessageBeep(
                    winsound.MB_ICONEXCLAMATION
                )

                window.after(1500, alarm)

        except tk.TclError:
            return

    alarm()

    window.focus_force()

    print("POPUP PERINGATAN DITAMPILKAN")


# ==================================================
# 12. AUTO CLOSE KETIKA MASALAH PULIH
# ==================================================

def recover_alert():

    global popup_window
    global popup_visible

    print("\nMICROPHONE KEMBALI NORMAL")
    print("MASALAH MIC SELESAI - ALERT DITUTUP")

    if popup_window is not None:

        try:

            if popup_window.winfo_exists():
                popup_window.destroy()

        except tk.TclError:
            pass

        popup_window = None

    with lock:
        popup_visible = False

    gc.collect()


# ==================================================
# 13. MONITORING MICROPHONE DAN MUTE
# ==================================================

def monitor_microphone():

    global alert_active
    global alert_reason
    global popup_visible
    global next_popup_time

    while not stop_event.is_set():

        now = time.monotonic()
        action = None

        with lock:

            desired_reason = None

            # PRIORITAS PERTAMA: MUTE OBS
            if mute_active:

                if (
                    mute_since is not None
                    and now - mute_since >= MUTE_TIMEOUT
                ):

                    desired_reason = "mute"

            # JIKA TIDAK MUTE, PERIKSA AUDIO
            else:

                if (
                    alert_active
                    and alert_reason == "no_audio"
                ):

                    if (
                        stable_since is not None
                        and now - stable_since >= RECOVERY_CONFIRM
                    ):

                        desired_reason = None

                    else:

                        desired_reason = "no_audio"

                elif now - last_audio_time >= TIMEOUT:

                    desired_reason = "no_audio"

            # ALERT SELESAI
            if desired_reason is None and alert_active:

                alert_active = False
                alert_reason = None
                popup_visible = False

                action = "recover"

            # ALERT BARU
            elif desired_reason is not None and not alert_active:

                alert_active = True
                alert_reason = desired_reason
                popup_visible = True

                if desired_reason == "mute":
                    interval = MUTE_REAPPEAR_INTERVAL
                else:
                    interval = REAPPEAR_INTERVAL

                next_popup_time = now + interval

                action = "new_alert"

            # JENIS ALERT BERUBAH
            elif (
                desired_reason is not None
                and alert_active
                and desired_reason != alert_reason
            ):

                alert_reason = desired_reason

                if desired_reason == "mute":
                    next_popup_time = now + MUTE_REAPPEAR_INTERVAL
                else:
                    next_popup_time = now + REAPPEAR_INTERVAL

                action = "update"

            # POPUP MUNCUL KEMBALI
            elif (
                alert_active
                and not popup_visible
                and now >= next_popup_time
            ):

                popup_visible = True

                if alert_reason == "mute":
                    next_popup_time = now + MUTE_REAPPEAR_INTERVAL
                else:
                    next_popup_time = now + REAPPEAR_INTERVAL

                action = "reopen"

        if action is not None:
            ui_queue.put(action)

        stop_event.wait(CHECK_INTERVAL)


# ==================================================
# 14. PROSES ANTRIAN GUI
# ==================================================

def process_ui_queue():

    if shutdown_requested.is_set():

        shutdown_program()
        return

    try:

        while True:

            action = ui_queue.get_nowait()

            if action == "new_alert":

                print("\nPERINGATAN MICROPHONE AKTIF")

                show_popup()

            elif action == "reopen":

                print("\nPOPUP MUNCUL KEMBALI")

                show_popup()

            elif action == "update":

                print("\nSTATUS PERINGATAN BERUBAH")

                update_popup_text()

            elif action == "recover":

                recover_alert()

    except queue.Empty:
        pass

    if not shutdown_requested.is_set():

        root.after(100, process_ui_queue)


# ==================================================
# 15. CTRL + C HANDLER
# ==================================================

def handle_sigint(signum, frame):

    shutdown_requested.set()


# ==================================================
# 16. SHUTDOWN PROGRAM
# ==================================================

def shutdown_program():

    global popup_window
    global event_client
    global shutdown_done

    if shutdown_done:
        return

    shutdown_done = True

    print("\n====================================")
    print("CTRL + C DITEKAN")
    print("MENGHENTIKAN SISTEM OBS...")
    print("====================================")

    stop_event.set()

    if popup_window is not None:

        try:
            popup_window.destroy()

        except tk.TclError:
            pass

        popup_window = None

    if event_client is not None:

        try:

            event_client.disconnect()

            print("KONEKSI OBS DIPUTUS")

        except Exception as error:

            print("ERROR OBS:", error)

        event_client = None

    print("POPUP DITUTUP")
    print("ANIMASI GIF DIHENTIKAN")
    print("MONITORING DIHENTIKAN")
    print("PROGRAM BERHASIL DIHENTIKAN")

    root.destroy()


# ==================================================
# 17. KONEKSI OBS
# ==================================================

def connect_obs():

    global event_client
    global mute_active
    global mute_since
    global last_audio_time

    request_client = None

    try:

        print("\nMENGHUBUNGKAN KE OBS...")

        # MEMBACA STATUS MUTE SAAT PROGRAM DIMULAI
        request_client = obs.ReqClient(
            host=OBS_HOST,
            port=OBS_PORT,
            password=OBS_PASSWORD,
            timeout=3
        )

        mute_response = request_client.get_input_mute(
            MIC_NAME
        )

        initial_muted = bool(
            get_value(
                mute_response,
                "input_muted",
                get_value(mute_response, "inputMuted", False)
            )
        )

        request_client.disconnect()
        request_client = None

        with lock:

            mute_active = initial_muted

            if initial_muted:
                mute_since = time.monotonic()
            else:
                mute_since = None

        print(
            "STATUS MUTE AWAL:",
            "MUTE" if mute_active else "TIDAK MUTE"
        )

        # KONEKSI EVENT OBS
        event_client = obs.EventClient(
            host=OBS_HOST,
            port=OBS_PORT,
            password=OBS_PASSWORD,
            subs=obs.Subs.ALL
        )

        # EVENT AUDIO
        event_client.callback.register(
            on_input_volume_meters
        )

        # EVENT MUTE
        event_client.callback.register(
            on_input_mute_state_changed
        )

        print("OBS BERHASIL TERHUBUNG!")
        print("MICROPHONE:", MIC_NAME)
        print("MONITOR AUDIO: AKTIF")
        print("MONITOR MUTE OBS: AKTIF")

        last_audio_time = time.monotonic()

        return True

    except Exception as error:

        print("\nKONEKSI OBS GAGAL:", error)

        if request_client is not None:

            try:
                request_client.disconnect()
            except Exception:
                pass

        if event_client is not None:

            try:
                event_client.disconnect()
            except Exception:
                pass

        event_client = None

        return False


# ==================================================
# 18. PROGRAM UTAMA
# ==================================================

def main():

    global root

    signal.signal(
        signal.SIGINT,
        handle_sigint
    )

    print("========================================")
    print("       OBS MICROPHONE ALERT SYSTEM")
    print("========================================")

    print("Microphone       :", MIC_NAME)
    print("Audio Timeout    :", TIMEOUT, "detik")
    print("Audio Threshold  :", AUDIO_THRESHOLD)
    print("Mute Timeout     :", MUTE_TIMEOUT, "detik")
    print("Mute Reappear    :", MUTE_REAPPEAR_INTERVAL, "detik")
    print("Audio Reappear   :", REAPPEAR_INTERVAL, "detik")
    print("Recovery         :", RECOVERY_CONFIRM, "detik")

    # MEMBUAT TKINTER
    root = tk.Tk()
    root.withdraw()

    # MEMERIKSA GIF
    if not load_gif():

        print("PERINGATAN: GIF TIDAK BERHASIL DIMUAT.")
        print("PROGRAM TIDAK DILANJUTKAN.")

        root.destroy()
        return

    # KONEKSI OBS
    if not connect_obs():

        root.destroy()
        return

    # THREAD MONITORING
    monitor_thread = threading.Thread(
        target=monitor_microphone,
        daemon=True
    )

    monitor_thread.start()

    # PROSES GUI
    root.after(100, process_ui_queue)

    print("\n----------------------------------------")
    print("MONITORING AKTIF")
    print("Menunggu aktivitas microphone...")
    print("Deteksi mute OBS aktif.")
    print("Mute 2 detik = popup muncul.")
    print("Mute belum di-unmute = popup ulang 5 detik.")
    print("Tekan CTRL+C pada CMD untuk berhenti")
    print("----------------------------------------")

    try:

        root.mainloop()

    finally:

        stop_event.set()

        if event_client is not None:

            try:
                event_client.disconnect()

            except Exception:
                pass

            event_client = None

        print("PROGRAM SELESAI")


# ==================================================
# 19. JALANKAN PROGRAM
# ==================================================

if __name__== "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print("\nPROGRAM DIHENTIKAN OLEH PENGGUNA")

    except Exception as error:

        print("\nPROGRAM ERROR:", error)

        raise

    finally:

        stop_event.set()
