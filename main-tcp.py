# --- main.py: Robust TCP Monitoring with Auto-Recovery ---
import json
import time
import machine
import cellular
import gps
import usocket as socket

# ===== CONFIGURATION =====
# --- Hardware ---
WATCHDOG_TIMEOUT = 45  # seconds
LED_PIN = 27

# --- Network ---
APN = "internet"
APN_USER = ""
APN_PASS = ""

# --- MQTT ---
MQTT_HOST = "91.99.30.73"
MQTT_PORT = 1884
MQTT_USER = "moto"
MQTT_PASS = "Ikanisa@"

# --- TCP Server ---
TCP_HOST = "91.99.30.73"
TCP_PORT = 7580
TCP_TIMEOUT = 30
TCP_RECONNECT_DELAY = 10
TCP_HEARTBEAT_INTERVAL = 30
TCP_CONNECTION_TIMEOUT = 120  # 2 minutes without response

# --- Recovery Settings ---
MAX_TCP_ATTEMPTS = 5
MAX_GPRS_ATTEMPTS = 3
FORCED_RESTART_INTERVAL = 300  # 5 minutes between forced restarts
HEALTH_CHECK_INTERVAL = 60     # 1 minute

# --- Timing Intervals ---
HEARTBEAT_INTERVAL = 5
GPS_PUBLISH_INTERVAL = 2
SMS_CHECK_INTERVAL = 10

# --- Network (Multi-APN Support) ---
APN_LIST = [
    {"apn": "internet", "user": "", "pass": ""},
    {"apn": "web.mtn.rw", "user": "", "pass": ""},
    {"apn": "mtn", "user": "", "pass": ""},
    {"apn": "airtel", "user": "", "pass": ""},
    {"apn": "rwanda.airtel.com", "user": "", "pass": ""}
]

# ===== GLOBAL STATE =====


class DeviceState:
    def __init__(self):
        self.imei = cellular.get_imei()
        self.client = None
        self.tcp_sock = None
        self.led = machine.Pin(LED_PIN, machine.Pin.OUT, 0)

        # Connection Health
        self.tcp_connection_healthy = False
        self.last_tcp_response = 0
        self.tcp_connect_attempts = 0
        self.gprs_connect_attempts = 0
        self.last_forced_restart = 0

        # GPS
        self.gps_ready = False
        self.gps_start_time = time.time()

        # Timers
        self.last_heartbeat = 0
        self.last_gps_publish = 0
        self.last_sms_check = 0
        self.last_tcp_heartbeat = 0
        self.last_tcp_connect_attempt = 0
        self.last_health_check = 0

        # SMS
        self.sms_received_flag = False
        self.pending_sms_messages = []

        # Topics
        self.mqtt_topic_gps = "mototrack/" + str(self.imei) + "/gps"
        self.mqtt_topic_cmd = "mototrack/" + str(self.imei) + "/cmd"
        self.mqtt_topic_heartbeat = "mototrack/" + \
            str(self.imei) + "/heartbeat"

        print("📱 Device IMEI: " + str(self.imei))


# Initialize global state
state = DeviceState()

# ===== HARDWARE MANAGEMENT =====


def setup_hardware():
    """Initialize hardware components"""
    try:
        # Enable hardware watchdog
        machine.watchdog_on(WATCHDOG_TIMEOUT)
        print("✅ Watchdog enabled")

        # Register SMS handler
        cellular.on_sms(sms_handler)
        print("✅ SMS handler registered")

        return True
    except Exception as e:
        print("❌ Hardware setup failed: " + str(e))
        return False


def led_blink(times=3, interval=0.1):
    """Blink LED for status indication"""
    for _ in range(times):
        state.led.value(1)
        time.sleep(interval)
        state.led.value(0)
        time.sleep(interval)


def led_error_pattern():
    """Blink pattern for connection errors"""
    for _ in range(5):
        state.led.value(1)
        time.sleep(0.5)
        state.led.value(0)
        time.sleep(0.5)


def led_connection_success():
    """Pattern for successful connection"""
    for _ in range(2):
        state.led.value(1)
        time.sleep(0.2)
        state.led.value(0)
        time.sleep(0.2)

# ===== NETWORK MANAGEMENT =====


def connect_gprs():
    """Try multiple APNs until GPRS connects successfully"""
    print("➡️ Connecting GPRS (multi-APN)...")

    for apn_entry in APN_LIST:
        apn = apn_entry["apn"]
        user = apn_entry["user"]
        pwd = apn_entry["pass"]

        print("🔄 Trying APN: " + apn)
        try:
            cellular.gprs(apn, user, pwd)
            print("✅ GPRS connected via APN: " + apn)
            led_connection_success()
            state.gprs_connect_attempts = 0
            return True
        except Exception as e:
            print("❌ APN " + apn + " failed: " + str(e))
            state.gprs_connect_attempts += 1
            time.sleep(2)

    print("⚠️ All APN attempts failed, scheduling restart...")
    schedule_restart()
    return False


def restart_gprs():
    """Restart GPRS connection"""
    print("🔄 Restarting GPRS connection...")
    try:
        cellular.gprs_disconnect()
        time.sleep(5)  # Wait for disconnect to complete
        return connect_gprs()
    except Exception as e:
        print("❌ GPRS restart failed: " + str(e))
        return False

# ===== TCP CONNECTION MANAGEMENT =====


def tcp_connect():
    """Establish TCP connection to server"""
    global state

    try:
        # Close existing socket if any
        if state.tcp_sock:
            try:
                state.tcp_sock.close()
            except:
                pass
            state.tcp_sock = None

        print("🔌 Attempting TCP connection to " +
              str(TCP_HOST) + ":" + str(TCP_PORT))

        # Create new socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(TCP_TIMEOUT)

        # Connect to server
        s.connect((TCP_HOST, TCP_PORT))
        state.tcp_sock = s

        # Configure socket for non-blocking reads
        s.setblocking(False)

        print("⚡ TCP connected successfully")

        # Reset health monitoring
        state.last_tcp_response = time.time()
        state.tcp_connection_healthy = True

        # Send connection announcement
        send_connection_announcement()

        state.last_tcp_connect_attempt = time.time()
        state.tcp_connect_attempts = 0
        led_connection_success()
        return True

    except Exception as e:
        print("❌ TCP connection failed: " + str(e))
        state.tcp_sock = None
        state.tcp_connection_healthy = False
        state.last_tcp_connect_attempt = time.time()
        state.tcp_connect_attempts += 1
        return False


def send_connection_announcement():
    """Send initial connection message to server"""
    connect_msg = {
        "imei": state.imei,
        "type": "connection",
        "cmd": "connection",
        "ts": int(time.time()),
        "capabilities": ["ussd", "sms", "ping", "gps", "airtime", "tcp_monitoring"]
    }
    send_tcp_message(connect_msg)
    print("✅ Connection announcement sent")


def check_connection_health():
    """
    Comprehensive connection health check
    Returns True if healthy, False if problems detected
    """
    current_time = time.time()

    # Check if TCP connection exists
    if state.tcp_sock is None:
        print("⚠️ TCP socket is None")
        state.tcp_connection_healthy = False
        return False

    # Check if we've received any TCP responses recently
    if current_time - state.last_tcp_response > TCP_CONNECTION_TIMEOUT:
        print("⚠️ No TCP response for " +
              str(int(current_time - state.last_tcp_response)) + " seconds")
        state.tcp_connection_healthy = False
        return False

    # Test if socket is still writable
    try:
        test_msg = {
            "imei": state.imei,
            "type": "health_check",
            "cmd": "ping",
            "ts": int(time.time())
        }
        send_tcp_message(test_msg)
        state.tcp_connection_healthy = True
        return True
    except Exception as e:
        print("❌ TCP health check failed: " + str(e))
        state.tcp_connection_healthy = False
        return False


def ensure_tcp_connection():
    """Ensure TCP connection is active with health checking"""
    if state.tcp_sock is None:
        return tcp_connect()

    # Check connection health
    if not check_connection_health():
        print("⚠️ TCP connection unhealthy, attempting recovery...")
        return attempt_recovery()

    return True


def attempt_recovery():
    """
    Attempt to recover connectivity with escalating measures
    """
    current_time = time.time()

    print("🔄 Attempting recovery (attempt " +
          str(state.tcp_connect_attempts + 1) + ")")
    led_error_pattern()

    # Step 1: Try reconnecting TCP
    if tcp_connect():
        print("✅ Recovery successful - TCP reconnected")
        return True

    # Step 2: After multiple failures, restart GPRS
    if state.tcp_connect_attempts >= 3:
        print("🔄 Restarting GPRS connection...")
        if restart_gprs() and tcp_connect():
            print("✅ Recovery successful - GPRS restarted")
            return True

    # Step 3: Final resort - device restart
    if state.tcp_connect_attempts >= MAX_TCP_ATTEMPTS:
        if current_time - state.last_forced_restart > FORCED_RESTART_INTERVAL:
            print("🔄 Max recovery attempts reached - forcing device restart")
            schedule_restart()
        else:
            print("⚠️ Would restart but too soon since last restart")

    return False


def schedule_restart():
    """Schedule a device restart with cleanup"""
    print("🔄 Scheduling device restart...")
    state.last_forced_restart = time.time()
    cleanup()
    time.sleep(2)
    machine.reset()

# ===== TCP MESSAGE HANDLING =====


def send_tcp_message(message_dict):
    """Send JSON message over TCP"""
    if not state.tcp_sock:
        raise Exception("TCP socket not available")

    message = json.dumps(message_dict) + "\n"
    state.tcp_sock.send(message.encode())


def send_tcp_heartbeat():
    """Send TCP heartbeat to maintain connection"""
    if not ensure_tcp_connection():
        return False

    try:
        heartbeat_msg = {
            "imei": state.imei,
            "type": "heartbeat",
            "cmd": "ping",
            "ts": int(time.time())
        }
        send_tcp_message(heartbeat_msg)
        print("💓 TCP heartbeat sent")
        state.last_tcp_heartbeat = time.time()
        return True
    except Exception as e:
        print("❌ TCP heartbeat failed: " + str(e))
        state.tcp_sock = None
        state.tcp_connection_healthy = False
        return False


tcp_buffer = ""


def tcp_check_response():
    """Check for and process incoming TCP messages"""
    global tcp_buffer

    if state.tcp_sock is None:
        return False

    try:
        # Non-blocking read
        while True:
            try:
                chunk = state.tcp_sock.recv(512).decode()
                if not chunk:
                    break
                tcp_buffer += chunk

                # Update last response time for health monitoring
                state.last_tcp_response = time.time()
                state.tcp_connection_healthy = True

                # Process complete messages
                while "\n" in tcp_buffer:
                    line, tcp_buffer = tcp_buffer.split("\n", 1)
                    line = line.strip()
                    if line:
                        process_tcp_message(line)

            except OSError as e:
                if "11" in str(e) or "EAGAIN" in str(e):  # No data available
                    break
                else:
                    print("❌ TCP read error: " + str(e))
                    state.tcp_sock = None
                    state.tcp_connection_healthy = False
                    return False
            except Exception as e:
                print("❌ TCP read exception: " + str(e))
                state.tcp_sock = None
                state.tcp_connection_healthy = False
                return False

        return True

    except Exception as e:
        print("❌ TCP check error: " + str(e))
        state.tcp_sock = None
        state.tcp_connection_healthy = False
        return False


def process_tcp_message(message):
    """Process incoming TCP message from server"""
    try:
        print("📨 Raw TCP message: " + str(message))
        data = json.loads(message)
        print("📨 TCP parsed: " + str(data))

        # Update last response time
        state.last_tcp_response = time.time()

        # Handle both 'cmd' and 'type' fields
        cmd = data.get("cmd") or data.get("type")

        if not cmd:
            print("⚠️ No command in TCP message, ignoring")
            return

        # Handle server responses
        if cmd in ["ping", "welcome", "connection_ack", "pong"]:
            print("🔄 Received " + str(cmd) + " from server")
            state.last_tcp_response = time.time()
            if cmd == "connection_ack":
                led_blink(2, 0.1)

        elif cmd == "ussd":
            handle_ussd_command(data)
        elif cmd == "sms":
            handle_sms_command(data)
        elif cmd == "airtime":
            handle_airtime_command(data)
        else:
            print("❓ Unknown TCP command: " + str(cmd) + ", ignoring")

    except Exception as e:
        print("❌ TCP message processing error: " +
              str(e) + " - Message: " + str(message))


def handle_ussd_command(data):
    """Handle USSD command from server"""
    code = data.get("code")
    msg_id = data.get("id")  # Get session_id from server

    if not code:
        return

    print("🔄 Executing USSD: " + str(code) + " (session: " + str(msg_id) + ")")

    # ✅ FIX: Use the FAST USSD function with watchdog protection
    result = send_ussd_fast(code)

    # ✅ FIXED: Include session_id in response
    ussd_response = {
        "imei": state.imei,
        "type": "ussd_response",
        "cmd": "ussd_response",
        "id": msg_id,
        "ussd_code": code,
        "result": result,
        "success": result is not None and "failed" not in str(result).lower() and "timeout" not in str(result).lower(),
        "ts": int(time.time())
    }
    try:
        if ensure_tcp_connection():
            send_tcp_message(ussd_response)
            state.last_tcp_response = time.time()
            print("📡 USSD result sent via TCP")
            led_blink(2, 0.1)
    except Exception as e:
        print("❌ USSD response send failed: " + str(e))
        state.tcp_sock = None


def handle_sms_command(data):
    """Handle SMS command from server"""
    number = data.get("number")
    message_text = data.get("message")
    msg_id = data.get("id")  # Get session_id

    if not number or not message_text:
        return

    print("📤 Sending SMS to: " + str(number) +
          " (session: " + str(msg_id) + ")")
    success = send_sms(number, message_text)

    # Include session_id
    sms_response = {
        "imei": state.imei,
        "type": "sms_response",
        "cmd": "sms_response",
        "id": msg_id,
        "number": number,
        "success": success,
        "ts": int(time.time())
    }
    try:
        if ensure_tcp_connection():
            send_tcp_message(sms_response)
            state.last_tcp_response = time.time()
            print("📡 SMS result sent via TCP")
            led_blink(2, 0.1)
    except Exception as e:
        print("❌ SMS response send failed: " + str(e))
        state.tcp_sock = None


def handle_airtime_command(data):
    """Handle airtime command from server"""
    phone = data.get("phone")
    amount = data.get("amount")
    msg_id = data.get("id")  # Get session_id

    if not phone or not amount:
        return

    print("💰 Loading airtime: " + str(phone) + " " +
          str(amount) + " (session: " + str(msg_id) + ")")

    # ✅ FIX: Use the FAST USSD function for airtime
    success = load_airtime_fast(phone, amount)

    # Include session_id
    airtime_response = {
        "imei": state.imei,
        "type": "airtime_response",
        "cmd": "airtime_response",
        "id": msg_id,  # Echo back session_id
        "phone": phone,
        "amount": amount,
        "success": success,
        "ts": int(time.time())
    }
    try:
        if ensure_tcp_connection():
            send_tcp_message(airtime_response)
            state.last_tcp_response = time.time()
            print("📡 Airtime result sent via TCP")
            led_blink(3, 0.1)
    except Exception as e:
        print("❌ Airtime response send failed: " + str(e))
        state.tcp_sock = None

# ===== GPS MANAGEMENT =====


def init_gps():
    """Initialize GPS module"""
    try:
        print("🛰️ Starting GPS...")
        gps.on()
        state.gps_ready = True
        state.gps_start_time = time.time()
        print("✅ GPS started")
        return True
    except Exception as e:
        print("❌ GPS init error: " + str(e))
        state.gps_ready = False
        return False


def get_gps_data():
    """Get current GPS data with retry logic"""
    if not state.gps_ready:
        if not init_gps():
            return None, None, None, False

    for attempt in range(3):
        try:
            loc = gps.get_location()
            sats = gps.get_satellites()
            print("🛰️ GPS attempt " + str(attempt+1) +
                  ": loc=" + str(loc) + ", sats=" + str(sats))

            if loc and len(loc) == 2 and loc[0] is not None and loc[1] is not None:
                lat, lon = float(loc[0]), float(loc[1])
                sats_count = {
                    "used": sats[0] if sats else 0,
                    "visible": sats[1] if sats and len(sats) > 1 else 0
                }
                return lat, lon, sats_count, True
            time.sleep(1)
        except Exception as e:
            print("❌ GPS read error (attempt " + str(attempt+1) + "): " + str(e))
            time.sleep(1)
    return None, None, None, False

# ===== MQTT MANAGEMENT =====


def mqtt_connect():
    """Connect to MQTT broker"""
    try:
        from umqtt import simple
    except Exception:
        import upip
        upip.install("micropython-umqtt.simple")
        from umqtt import simple

    try:
        c = simple.MQTTClient(
            client_id="a9g-" + str(state.imei),
            server=MQTT_HOST,
            port=MQTT_PORT,
            user=MQTT_USER,
            password=MQTT_PASS
        )
        c.connect()
        c.set_callback(on_cmd)
        c.subscribe(state.mqtt_topic_cmd)
        print("✅ MQTT connected & subscribed")
        return c
    except Exception as e:
        print("❌ MQTT connection failed: " + str(e))
        return None


def send_mqtt_heartbeat():
    """Send MQTT heartbeat"""
    if not state.client:
        return False

    try:
        payload = {
            "imei": state.imei,
            "ts": int(time.time()),
            "type": "heartbeat"
        }
        try:
            payload["battery"] = cellular.battery_level()
            payload["signal"] = cellular.signal_strength()
        except Exception:
            pass

        state.client.publish(state.mqtt_topic_heartbeat, json.dumps(payload))
        print("💓 MQTT heartbeat sent")
        return True
    except Exception as e:
        print("❌ MQTT heartbeat failed: " + str(e))
        return False


def publish_gps_mqtt():
    """Publish GPS data via MQTT"""
    if not state.client:
        print("⚠️ MQTT client not connected")
        return False

    lat, lon, sats, gps_valid = get_gps_data()
    if not gps_valid or lat is None or lon is None:
        print("⚠️ No valid GPS data for MQTT")
        return False

    try:
        payload = {
            "lat": lat,
            "lng": lon,
            "sats": sats,
            "imei": state.imei,
            "ts": int(time.time()),
            "speed": 0,
            "altitude": 0,
            "heading": 0
        }
        try:
            payload["battery"] = cellular.battery_level()
            payload["signal"] = cellular.signal_strength()
        except Exception:
            pass

        state.client.publish(state.mqtt_topic_gps, json.dumps(payload))
        print("📍 GPS published via MQTT")
        return True
    except Exception as e:
        print("❌ MQTT GPS publish failed: " + str(e))
        return False


def on_cmd(topic, msg):
    """Handle MQTT commands"""
    try:
        data = json.loads(msg.decode())
        print("📨 MQTT received: " + str(data))
        cmd = data.get("cmd")

        if cmd == "ping":
            print("🔄 Ping received (MQTT)")
            led_blink(2, 0.1)

    except Exception as e:
        print("❌ MQTT command error: " + str(e))

# ===== SMS FUNCTIONALITY =====


def sms_handler(evt):
    """Handle incoming SMS events"""
    try:
        if evt == cellular.SMS_RECEIVED:
            print("📨 SMS received event triggered")
            state.sms_received_flag = True
            led_blink(2, 0.1)
    except Exception as e:
        print("❌ SMS handler error: " + str(e))


def send_sms(number, message):
    """Send SMS message"""
    try:
        sms = cellular.SMS(number, message)
        sms.send()
        print("📤 SMS sent to " + str(number))
        return True
    except Exception as e:
        print("❌ SMS send failed: " + str(e))
        return False


def read_sms():
    """Read new SMS messages"""
    if not state.sms_received_flag:
        return False

    try:
        print("📨 Reading new SMS messages...")
        sms_list = cellular.SMS.list()

        if not sms_list:
            state.sms_received_flag = False
            return False

        print("Found " + str(len(sms_list)) + " SMS messages")

        for sms in sms_list:
            try:
                if isinstance(sms, tuple) and len(sms) >= 2:
                    sms_data = {
                        "number": sms[0],
                        "message": sms[1],
                        "timestamp": int(time.time())
                    }
                elif isinstance(sms, dict):
                    sms_data = {
                        "number": sms.get('number', 'Unknown'),
                        "message": sms.get('message', ''),
                        "timestamp": sms.get('timestamp', int(time.time()))
                    }
                else:
                    sms_data = {
                        "number": "Unknown",
                        "message": str(sms),
                        "timestamp": int(time.time())
                    }

                state.pending_sms_messages.append(sms_data)
                print("📨 Queued SMS from: " + str(sms_data['number']))

            except Exception as e:
                print("❌ Error processing SMS: " + str(e))
                continue

        state.sms_received_flag = False
        return len(state.pending_sms_messages) > 0

    except Exception as e:
        print("❌ SMS read failed: " + str(e))
        state.sms_received_flag = False
        return False


def publish_sms_via_tcp():
    """Forward received SMS via TCP"""
    if not state.pending_sms_messages:
        return False

    if not ensure_tcp_connection():
        print("⚠️ Cannot send SMS - TCP not connected")
        return False

    try:
        for sms in state.pending_sms_messages:
            payload = {
                "imei": state.imei,
                "type": "sms_received",
                "cmd": "sms_received",
                "from": sms["number"],
                "message": sms["message"],
                "timestamp": sms["timestamp"]
            }
            send_tcp_message(payload)
            print("📨 SMS forwarded via TCP: " + str(sms['number']))

        state.pending_sms_messages = []
        return True
    except Exception as e:
        print("❌ SMS TCP send failed: " + str(e))
        state.tcp_sock = None
        return False


# ===== USSD & AIRTIME =====
USSD_TIMEOUT = 15
USSD_RETRY_LIMIT = 2


def send_ussd_fast(code):
    """
    ✅ SIMPLE & ROBUST USSD execution - TARGETED FIX
    """
    print("USSD: " + code)

    for attempt in range(USSD_RETRY_LIMIT):
        try:
            print("Attempt " + str(attempt+1))
            result = cellular.ussd(code)

            # Reset watchdog
            try:
                machine.watchdog_reset()
            except:
                pass

            print("Raw result: " + str(result))

            # ✅ FIXED: Extract actual USSD response text
            if result:
                # Handle tuple - extract the actual message (usually index 1)
                if type(result) is tuple:
                    if len(result) >= 2 and result[1]:
                        # This is the actual USSD response
                        text = str(result[1]).strip()
                        if text and text != 'None':
                            print("USSD OK (message): " + text)
                            return text
                    # Fallback to first non-empty item
                    for item in result:
                        if item and str(item).strip() and str(item).strip() != 'None':
                            text = str(item).strip()
                            print("USSD OK (fallback): " + text)
                            return text

                # Handle string
                elif type(result) is str:
                    text = result.strip()
                    if text:
                        print("USSD OK (string): " + text)
                        return text

            print("Empty result")
            time.sleep(2)

        except Exception as e:
            print("USSD error: " + str(e))
            try:
                machine.watchdog_reset()
            except:
                pass
            time.sleep(2)

    print("USSD failed: " + code)
    return "Failed after " + str(USSD_RETRY_LIMIT) + " attempts"


def load_airtime_fast(phone, amount):
    """
    ✅ FAST airtime top-up using fast USSD
    """
    try:
        operator = "unknown"
        try:
            operator = cellular.network_operator().lower()
        except Exception:
            pass

        # Build USSD code
        if "mtn" in operator:
            ussd_code = "*182*2*1*" + phone + "*" + amount + "#"
        elif "airtel" in operator or "tigo" in operator:
            ussd_code = "*182*3*" + phone + "*" + amount + "#"
        else:
            ussd_code = "*182*2*1*" + phone + "*" + amount + "#"

        print("💰 Using USSD code: " + ussd_code)
        result = send_ussd_fast(ussd_code)  # ✅ Uses FAST USSD

        if result and "failed" not in result.lower() and "timeout" not in result.lower():
            print("✅ Airtime result:", result[:80])
            return True
        else:
            print("⚠️ Airtime USSD failed:", result)
            return False

    except Exception as e:
        print("❌ Airtime load failed: " + str(e))
        return False

# ===== CLEANUP =====


def cleanup():
    """Cleanup resources before restart"""
    print("🔌 Cleaning up...")
    try:
        gps.off()
    except Exception:
        pass
    if state.client:
        try:
            state.client.disconnect()
        except Exception:
            pass
    if state.tcp_sock:
        try:
            state.tcp_sock.close()
        except Exception:
            pass
    print("🔌 Cleanup completed")

# ===== MAIN APPLICATION =====


def main():
    """Main application loop"""
    print("🚀 Starting A9G Tracker with Robust TCP Monitoring...")

    # Initialize hardware
    if not setup_hardware():
        print("❌ Hardware setup failed - restarting")
        time.sleep(5)
        machine.reset()

    # Initial connections
    init_gps()
    if connect_gprs():
        state.client = mqtt_connect()
        tcp_connect()
    else:
        print("⚠️ GPRS failed at startup - will retry")

    # Initialize timers
    current_time = time.time()
    state.last_heartbeat = current_time
    state.last_gps_publish = current_time
    state.last_sms_check = current_time
    state.last_tcp_heartbeat = current_time
    state.last_health_check = current_time

    cycle_count = 0

    try:
        while True:
            try:
                machine.watchdog_reset()
            except Exception:
                pass

            current_time = time.time()
            cycle_count += 1

            # Status reporting
            if cycle_count % 100 == 0:
                print("🔁 Cycle " + str(cycle_count))
                health_status = "healthy" if state.tcp_connection_healthy else "unhealthy"
                print("📊 Connection Health: " + health_status + ", Last response: " +
                      str(int(current_time - state.last_tcp_response)) + "s ago")

            # Status LED
            led_blink(1, 0.05)

            # === CONNECTION MANAGEMENT ===
            # Ensure TCP connection is healthy
            if not ensure_tcp_connection():
                print("⚠️ TCP connection not available")

            # TCP heartbeat
            if state.tcp_sock and current_time - state.last_tcp_heartbeat >= TCP_HEARTBEAT_INTERVAL:
                send_tcp_heartbeat()

            # Periodic health check
            if current_time - state.last_health_check >= HEALTH_CHECK_INTERVAL:
                if not check_connection_health():
                    print("⚠️ Periodic health check failed")
                    attempt_recovery()
                state.last_health_check = current_time

            # === MQTT MANAGEMENT ===
            # Reconnect MQTT if needed
            if state.client is None:
                if connect_gprs():
                    state.client = mqtt_connect()
                    time.sleep(2)

            # Process MQTT messages
            if state.client:
                try:
                    state.client.check_msg()
                except Exception as e:
                    print("❌ MQTT check failed: " + str(e))
                    state.client = None

            # MQTT Heartbeat
            if current_time - state.last_heartbeat >= HEARTBEAT_INTERVAL:
                send_mqtt_heartbeat()
                state.last_heartbeat = current_time

            # === GPS PUBLISHING ===
            if current_time - state.last_gps_publish >= GPS_PUBLISH_INTERVAL:
                publish_gps_mqtt()
                state.last_gps_publish = current_time

            # === SMS PROCESSING ===
            if current_time - state.last_sms_check >= SMS_CHECK_INTERVAL:
                if read_sms():
                    publish_sms_via_tcp()
                state.last_sms_check = current_time

            # === TCP MESSAGE PROCESSING ===
            tcp_check_response()

            time.sleep(0.5)

    except KeyboardInterrupt:
        print("🔌 KeyboardInterrupt - stopping")
    except Exception as e:
        print("❌ Unexpected error in main loop: " + str(e))
        # Force restart on unexpected errors
        print("🔄 Unexpected error - restarting device")
        time.sleep(5)
        machine.reset()
    finally:
        cleanup()
        print("🔌 Tracker stopped")


if __name__ == "__main__":
    main()
