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
OBS_PASSWORD = "eIvf0erMSlZwoCxB"

# Nama input microphone di OBS
MIC_NAME = "mic"

# Lokasi GIF peringatan
GIF_PATH = r"C:\Users\Thinkpad\Desktop\arjun_video.gif"

# Pengaturan deteksi microphone
TIMEOUT = 3
AUDIO_THRESHOLD = 0.01
RECOVERY_CONFIRM = 0.5

# Jeda kemunculan popup setelah disilang
REAPPEAR_INTERVAL = 2.0

# Interval pemeriksaan monitoring
CHECK_INTERVAL = 0.1

# Kecepatan animasi GIF (milidetik)
FRAME_DELAY_MS = 100

# ==================================================
# 2. STATUS SISTEM
# ==================================================

last_audio_time = time.monotonic()
stable_since = None

alert_active = False
popup_visible = False
next_popup_time = 0

root = None
popup_window = None
gif_label = None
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
# 5. MEMBACA JUMLAH FRAME GIF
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

        color_table_size = 3 * (2 ** ((packed & 0x07) + 1))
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
# 6. MEMUAT GIF SECARA OPTIMAL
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
        print("Tidak memuat seluruh frame ke RAM.")

        return True

    except Exception as error:

        print("GAGAL MEMBACA GIF:", error)

        return False


# ==================================================
# 7. MEMUAT SATU FRAME GIF
# ==================================================

def get_gif_frame(index):

    try:

        frame = tk.PhotoImage(
            file=GIF_PATH,
            format=f"gif -index {index}"
        )

        return frame

    except tk.TclError as error:

        print(
            f"ERROR MEMUAT FRAME {index}:",
            error
        )

        return None


# ==================================================
# 8. ANIMASI GIF DI DALAM POPUP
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

        # Kembali ke frame pertama
        if index >= gif_frame_count:
            index = 0

        # Memuat hanya satu frame
        frame = get_gif_frame(index)

        if frame is None:
            return

        # Menampilkan frame
        label.configure(image=frame)

        # Menyimpan referensi frame aktif saja
        label.image = frame

        current_gif_index = index

        next_index = index + 1

        # Menjadwalkan frame berikutnya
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
# 9. SHOW POPUP + VIDEO GIF
# ==================================================

def show_popup():

    global popup_window
    global popup_visible
    global current_gif_index

    with lock:

        if not alert_active:
            return

    if popup_window is not None:

        try:

            if popup_window.winfo_exists():
                return

        except tk.TclError:
            popup_window = None

    window = tk.Toplevel(root)

    popup_window = window

    window.title("OBS - MICROPHONE ALERT")
    window.geometry("600x750")
    window.resizable(False, False)
    window.attributes("-topmost", True)

    # JUDUL
    tk.Label(
        window,
        text="⚠️ PERINGATAN!",
        font=("Arial", 40, "bold"),
        fg="red"
    ).pack(pady=(15, 5))

    # PESAN UTAMA
    # tk.Label(
    #     window,
    #     text="MICROPHONE TIDAK TERDETEKSI!",
    #     font=("Arial", 16, "bold")
    # ).pack(pady=5)

    # tk.Label(
    #     window,
    #     text="Tidak ada aktivitas suara selama 10 detik.",
    #     font=("Arial", 11)
    # ).pack(pady=5)

    # tk.Label(
    #     window,
    #     text="Silakan periksa microphone OBS!",
    #     font=("Arial", 12)
    # ).pack(pady=5)

    # AREA VIDEO GIF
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
        width=500,
        height=500
    )

    video_label.pack()

    # MEMULAI GIF DARI FRAME PERTAMA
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

    # FUNGSI MENUTUP POPUP
    def close_popup():

        global popup_window
        global popup_visible
        global next_popup_time

        with lock:

            popup_visible = False

            next_popup_time = (
                time.monotonic() + REAPPEAR_INTERVAL
            )

        try:
            video_label.configure(image="")
            video_label.image = None
            window.destroy()

        except tk.TclError:
            pass

        popup_window = None

        print(
            "POP-UP DITUTUP - MONITORING TETAP BERJALAN"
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

        if not window.winfo_exists():
            return

        with lock:
            active = alert_active

        if active:

            winsound.MessageBeep(
                winsound.MB_ICONEXCLAMATION
            )

            window.after(1500, alarm)

    alarm()

    window.focus_force()

    print("POP-UP PERINGATAN DITAMPILKAN")


# ==================================================
# 10. AUTO CLOSE KETIKA MIC PULIH
# ==================================================

def recover_alert():

    global popup_window
    global popup_visible

    print("\nMICROPHONE KEMBALI AKTIF")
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
# 11. MONITORING MICROPHONE
# ==================================================

def monitor_microphone():

    global alert_active
    global popup_visible
    global next_popup_time
    global stable_since

    while not stop_event.is_set():

        now = time.monotonic()
        action = None

        with lock:

            # MIC NORMAL KEMBALI STABIL 1 DETIK
            if (
                alert_active
                and stable_since is not None
                and now - stable_since >= RECOVERY_CONFIRM
            ):

                alert_active = False
                popup_visible = False
                stable_since = None

                action = "recover"

            # MIC MATI SELAMA 10 DETIK
            elif (
                not alert_active
                and now - last_audio_time >= TIMEOUT
            ):

                alert_active = True
                popup_visible = True

                next_popup_time = (
                    now + REAPPEAR_INTERVAL
                )

                action = "new_alert"

            # POPUP MUNCUL LAGI SETELAH DISILANG
            elif (
                alert_active
                and not popup_visible
                and now >= next_popup_time
            ):

                popup_visible = True

                next_popup_time = (
                    now + REAPPEAR_INTERVAL
                )

                action = "reopen"

        if action is not None:

            ui_queue.put(action)

        stop_event.wait(CHECK_INTERVAL)


# ==================================================
# 12. PROSES ANTRIAN GUI
# ==================================================

def process_ui_queue():

    if shutdown_requested.is_set():

        shutdown_program()
        return

    try:

        while True:

            action = ui_queue.get_nowait()

            if action == "new_alert":

                print(
                    "\nMIC TIDAK AKTIF - PERINGATAN MUNCUL"
                )

                show_popup()

            elif action == "reopen":

                print(
                    "\nMIC MASIH BERMASALAH - POPUP MUNCUL KEMBALI"
                )

                show_popup()

            elif action == "recover":

                recover_alert()

    except queue.Empty:
        pass

    if not shutdown_requested.is_set():

        root.after(100, process_ui_queue)


# ==================================================
# 13. CTRL + C HANDLER
# ==================================================

def handle_sigint(signum, frame):

    shutdown_requested.set()


# ==================================================
# 14. SHUTDOWN PROGRAM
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

    # TUTUP POPUP
    if popup_window is not None:

        try:
            popup_window.destroy()

        except tk.TclError:
            pass

        popup_window = None

    # PUTUS KONEKSI OBS
    if event_client is not None:

        try:

            event_client.disconnect()

            print("KONEKSI OBS DIPUTUS")

        except Exception as error:

            print("ERROR OBS:", error)

        event_client = None

    print("POP-UP DITUTUP")
    print("ANIMASI GIF DIHENTIKAN")
    print("MONITORING DIHENTIKAN")
    print("PROGRAM BERHASIL DIHENTIKAN")

    root.destroy()


# ==================================================
# 15. KONEKSI OBS
# ==================================================

def connect_obs():

    global event_client

    try:

        print("\nMENGHUBUNGKAN KE OBS...")

        event_client = obs.EventClient(
            host=OBS_HOST,
            port=OBS_PORT,
            password=OBS_PASSWORD,
            subs=obs.Subs.HIGH_VOLUME
        )

        event_client.callback.register(
            on_input_volume_meters
        )

        print("OBS BERHASIL TERHUBUNG!")
        print("MICROPHONE:", MIC_NAME)

        return True

    except Exception as error:

        print("KONEKSI OBS GAGAL:", error)

        event_client = None

        return False


# ==================================================
# 16. PROGRAM UTAMA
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
    print("Timeout          :", TIMEOUT, "detik")
    print("Audio Threshold  :", AUDIO_THRESHOLD)
    print("Recovery         :", RECOVERY_CONFIRM, "detik")
    print("Popup Reappear   :", REAPPEAR_INTERVAL, "detik")

    # MEMBUAT TKINTER
    root = tk.Tk()
    root.withdraw()

    # MEMUAT DAN MEMERIKSA GIF
    if not load_gif():

        print("PERINGATAN: GIF TIDAK BERHASIL DIMUAT.")
        print("Program tidak dilanjutkan.")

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
# 17. JALANKAN PROGRAM
# ==================================================

if __name__ == "__main__":

    try:

        main()

    except KeyboardInterrupt:

        print("\nPROGRAM DIHENTIKAN OLEH PENGGUNA")

    except Exception as error:

        print("\nPROGRAM ERROR:", error)

        raise

    finally:

        stop_event.set()