# --- main.py: Robust MQTT Monitoring with Immediate USSD Response ---
import json
import time
import machine
import cellular
import gps
from umqtt.simple import MQTTClient

# ===== CONFIGURATION =====
# --- Hardware ---
WATCHDOG_TIMEOUT = 45  # seconds
LED_PIN = 27

# --- Network ---
APN = "internet"
APN_USER = ""
APN_PASS = ""

# --- MQTT Configuration ---
MQTT_HOST = "91.99.30.73"
MQTT_PORT = 1884
MQTT_USER = "moto"
MQTT_PASS = "Ikanisa@"
MQTT_KEEPALIVE = 60

# --- MQTT Topics ---
MQTT_TOPIC_GPS = "mototrack/{imei}/gps"
MQTT_TOPIC_CMD = "mototrack/{imei}/cmd"
MQTT_TOPIC_HEARTBEAT = "mototrack/{imei}/heartbeat"
MQTT_TOPIC_EVENTS = "mototrack/{imei}/events"
MQTT_TOPIC_STATUS = "mototrack/{imei}/status"

# --- MQTT Settings ---
MQTT_RECONNECT_DELAY = 10
MQTT_CONNECT_TIMEOUT = 30
MQTT_PUBLISH_TIMEOUT = 10

# --- Recovery Settings ---
MAX_MQTT_ATTEMPTS = 5
MAX_GPRS_ATTEMPTS = 3
FORCED_RESTART_INTERVAL = 300  # 5 minutes between forced restarts
HEALTH_CHECK_INTERVAL = 60     # 1 minute

# --- Timing Intervals ---
HEARTBEAT_INTERVAL = 30
GPS_PUBLISH_INTERVAL = 10
SMS_CHECK_INTERVAL = 10
MQTT_RECONNECT_CHECK = 30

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
        self.mqtt_client = None
        self.led = machine.Pin(LED_PIN, machine.Pin.OUT, 0)

        # MQTT Connection Health
        self.mqtt_connected = False
        self.last_mqtt_connect_attempt = 0
        self.mqtt_connect_attempts = 0
        self.gprs_connect_attempts = 0
        self.last_forced_restart = 0

        # GPS
        self.gps_ready = False
        self.gps_start_time = time.time()

        # Timers
        self.last_heartbeat = 0
        self.last_gps_publish = 0
        self.last_sms_check = 0
        self.last_health_check = 0
        self.last_mqtt_reconnect_check = 0

        # SMS
        self.sms_received_flag = False
        self.pending_sms_messages = []

        # USSD Session Management
        self.active_ussd_session = None
        self.last_ussd_response = None

        # Generate MQTT topics - FIXED: Use string formatting without f-strings
        imei_str = str(self.imei)
        self.mqtt_topic_gps = MQTT_TOPIC_GPS.replace("{imei}", imei_str)
        self.mqtt_topic_cmd = MQTT_TOPIC_CMD.replace("{imei}", imei_str)
        self.mqtt_topic_heartbeat = MQTT_TOPIC_HEARTBEAT.replace(
            "{imei}", imei_str)
        self.mqtt_topic_events = MQTT_TOPIC_EVENTS.replace("{imei}", imei_str)
        self.mqtt_topic_status = MQTT_TOPIC_STATUS.replace("{imei}", imei_str)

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


def init_gprs():
    """Initialize GPRS connection"""
    try:
        # This function might not be needed, but adding for safety
        print("🔄 Initializing GPRS...")
        return True
    except Exception as e:
        print("❌ GPRS init failed: " + str(e))
        return False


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

# ===== MQTT CONNECTION MANAGEMENT =====


def mqtt_connect():
    """Establish MQTT connection to broker"""
    global state

    try:
        # Close existing client if any
        if state.mqtt_client:
            try:
                state.mqtt_client.disconnect()
            except:
                pass
            state.mqtt_client = None

        # FIXED: Remove f-string
        print("🔌 Attempting MQTT connection to " +
              str(MQTT_HOST) + ":" + str(MQTT_PORT))

        # Create MQTT client - FIXED: Remove f-string
        client_id = "a9g-" + str(state.imei)
        client = MQTTClient(
            client_id=client_id,
            server=MQTT_HOST,
            port=MQTT_PORT,
            user=MQTT_USER,
            password=MQTT_PASS,
            keepalive=MQTT_KEEPALIVE
        )

        # Set callback for incoming messages
        client.set_callback(mqtt_message_handler)

        # Connect with timeout
        client.connect()

        # Subscribe to command topic
        client.subscribe(state.mqtt_topic_cmd)

        state.mqtt_client = client
        state.mqtt_connected = True

        print("✅ MQTT connected and subscribed successfully")

        # Send connection announcement
        send_connection_announcement()

        state.last_mqtt_connect_attempt = time.time()
        state.mqtt_connect_attempts = 0
        led_connection_success()
        return True

    except Exception as e:
        print("❌ MQTT connection failed: " + str(e))
        state.mqtt_client = None
        state.mqtt_connected = False
        state.last_mqtt_connect_attempt = time.time()
        state.mqtt_connect_attempts += 1
        return False


def send_connection_announcement():
    """Send initial connection message to MQTT broker"""
    connect_msg = {
        "imei": state.imei,
        "type": "connection",
        "cmd": "connection",
        "ts": int(time.time()),
        "capabilities": ["ussd", "sms", "ping", "gps", "airtime", "mqtt_monitoring"]
    }
    publish_mqtt_message(state.mqtt_topic_events, connect_msg)
    print("✅ Connection announcement sent via MQTT")


def check_mqtt_health():
    """
    Check MQTT connection health
    Returns True if healthy, False if problems detected
    """
    if state.mqtt_client is None:
        print("⚠️ MQTT client is None")
        return False

    try:
        # Try to ping the broker
        state.mqtt_client.ping()
        state.mqtt_connected = True
        return True
    except Exception as e:
        print("❌ MQTT health check failed: " + str(e))
        state.mqtt_connected = False
        return False


def ensure_mqtt_connection():
    """Ensure MQTT connection is active with health checking"""
    if state.mqtt_client is None or not state.mqtt_connected:
        return mqtt_connect()

    # Check connection health
    if not check_mqtt_health():
        print("⚠️ MQTT connection unhealthy, attempting recovery...")
        return attempt_recovery()

    return True


def attempt_recovery():
    """
    Attempt to recover connectivity with escalating measures
    """
    current_time = time.time()

    print("🔄 Attempting recovery (attempt " +
          str(state.mqtt_connect_attempts + 1) + ")")
    led_error_pattern()

    # Step 1: Try reconnecting MQTT
    if mqtt_connect():
        print("✅ Recovery successful - MQTT reconnected")
        return True

    # Step 2: After multiple failures, restart GPRS
    if state.mqtt_connect_attempts >= 3:
        print("🔄 Restarting GPRS connection...")
        if restart_gprs() and mqtt_connect():
            print("✅ Recovery successful - GPRS restarted")
            return True

    # Step 3: Final resort - device restart
    if state.mqtt_connect_attempts >= MAX_MQTT_ATTEMPTS:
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

# ===== MQTT MESSAGE HANDLING =====


def publish_mqtt_message(topic, message_dict):
    """Publish JSON message to MQTT topic - ENHANCED LOGGING"""
    if not state.mqtt_client or not state.mqtt_connected:
        print("❌ MQTT client not available for publishing")
        raise Exception("MQTT client not available")

    try:
        message = json.dumps(message_dict)
        state.mqtt_client.publish(topic, message)

        # FIXED: Better logging that shows actual content
        cmd_type = message_dict.get("cmd", message_dict.get("type", "data"))
        print("🚀 MQTT published to " + str(topic) + ": " + str(cmd_type))

        # Debug: Log full payload for GPS and heartbeat
        if cmd_type in ["gps", "heartbeat"]:
            print("   📦 Payload: " + str(message_dict))

        return True
    except Exception as e:
        print("❌ MQTT publish failed: " + str(e))
        state.mqtt_connected = False
        return False


def mqtt_message_handler(topic, message):
    """Handle incoming MQTT messages"""
    try:
        topic_str = topic.decode(
            'utf-8') if isinstance(topic, bytes) else str(topic)
        message_str = message.decode(
            'utf-8') if isinstance(message, bytes) else str(message)

        # FIXED: Remove f-string
        print("📨 MQTT message received on " + topic_str + ": " + message_str)

        data = json.loads(message_str)
        process_mqtt_command(data)

    except Exception as e:
        print("❌ MQTT message handler error: " + str(e))


def process_mqtt_command(data):
    """Process incoming MQTT command from server"""
    try:
        print("📨 MQTT parsed: " + str(data))

        # Handle both 'cmd' and 'type' fields
        cmd = data.get("cmd") or data.get("type")

        if not cmd:
            print("⚠️ No command in MQTT message, ignoring")
            return

        # Handle server responses
        if cmd in ["ping", "welcome", "connection_ack", "pong"]:
            print("🔄 Received " + str(cmd) + " from server")
            if cmd == "connection_ack":
                led_blink(2, 0.1)

        elif cmd == "ussd":
            handle_ussd_command(data)
        elif cmd == "sms":
            handle_sms_command(data)
        elif cmd == "airtime":
            handle_airtime_command(data)
        else:
            print("❓ Unknown MQTT command: " + str(cmd) + ", ignoring")

    except Exception as e:
        print("❌ MQTT command processing error: " + str(e))


def send_mqtt_heartbeat():
    """Send MQTT heartbeat to maintain connection"""
    if not ensure_mqtt_connection():
        return False

    try:
        heartbeat_msg = {
            "imei": state.imei,
            "type": "heartbeat",
            "cmd": "ping",
            "ts": int(time.time())
        }

        # Add battery and signal info if available
        try:
            heartbeat_msg["battery"] = cellular.battery_level()
            heartbeat_msg["signal"] = cellular.signal_strength()
        except Exception:
            pass

        publish_mqtt_message(state.mqtt_topic_heartbeat, heartbeat_msg)
        print("💓 MQTT heartbeat sent")
        return True
    except Exception as e:
        print("❌ MQTT heartbeat failed: " + str(e))
        state.mqtt_connected = False
        return False

# ===== ENHANCED USSD HANDLING =====


def handle_ussd_command(data):
    """Handle USSD command from server with ULTRA-FAST response"""
    code = data.get("code")
    msg_id = data.get("id")  # Get session_id from server

    if not code:
        return

    print("🔄 Executing USSD: " + str(code) + " (session: " + str(msg_id) + ")")

    # ✅ IMMEDIATE ACKNOWLEDGMENT - Send within 50ms
    ack_response = {
        "imei": state.imei,
        "type": "ussd_ack",
        "cmd": "ussd_ack",
        "id": msg_id,
        "status": "processing",
        "ts": int(time.time())
    }
    publish_mqtt_message(state.mqtt_topic_events, ack_response)
    print("📡 USSD ACK sent immediately")

    # Execute USSD with enhanced speed
    result = send_ussd_ultra_fast(code)

    # ✅ ULTRA-FAST FINAL RESPONSE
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

    # Send final result with maximum priority
    try:
        if ensure_mqtt_connection():
            publish_mqtt_message(state.mqtt_topic_events, ussd_response)
            print("📡 USSD result sent ULTRA-FAST via MQTT")
            led_blink(2, 0.1)

    except Exception as e:
        print("❌ USSD response send failed: " + str(e))
        state.mqtt_connected = False


def send_ussd_ultra_fast(code):
    """
    ✅ ULTRA-FAST USSD execution with immediate response
    """
    print("USSD: " + code)

    for attempt in range(2):  # Reduced retries for speed
        try:
            print("Attempt " + str(attempt+1))

            # Reset watchdog before USSD
            try:
                machine.watchdog_reset()
            except:
                pass

            # Execute USSD
            result = cellular.ussd(code)

            # Reset watchdog after USSD
            try:
                machine.watchdog_reset()
            except:
                pass

            print("Raw result: " + str(result))

            # ✅ FASTEST POSSIBLE RESULT EXTRACTION
            if result:
                # Handle tuple - extract the actual message
                if type(result) is tuple:
                    if len(result) >= 2 and result[1]:
                        text = str(result[1]).strip()
                        if text and text != 'None':
                            print("USSD OK (message): " + text)
                            return text
                    # Ultra-fast fallback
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
            if attempt == 0:  # Only sleep on first attempt failure
                time.sleep(1)

        except Exception as e:
            print("USSD error: " + str(e))
            try:
                machine.watchdog_reset()
            except:
                pass
            if attempt == 0:
                time.sleep(1)

    print("USSD failed: " + code)
    return "Failed after 2 attempts"


def handle_sms_command(data):
    """Handle SMS command from server with immediate response"""
    number = data.get("number")
    message_text = data.get("message")
    msg_id = data.get("id")

    if not number or not message_text:
        return

    print("📤 Sending SMS to: " + str(number) +
          " (session: " + str(msg_id) + ")")

    # Send immediate acknowledgment
    ack_response = {
        "imei": state.imei,
        "type": "sms_ack",
        "cmd": "sms_ack",
        "id": msg_id,
        "status": "processing",
        "ts": int(time.time())
    }
    publish_mqtt_message(state.mqtt_topic_events, ack_response)
    print("📡 SMS ACK sent immediately")

    success = send_sms(number, message_text)

    # Send final result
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
        if ensure_mqtt_connection():
            publish_mqtt_message(state.mqtt_topic_events, sms_response)
            print("📡 SMS result sent immediately via MQTT")
            led_blink(2, 0.1)
    except Exception as e:
        print("❌ SMS response send failed: " + str(e))
        state.mqtt_connected = False


def handle_airtime_command(data):
    """Handle airtime command from server with immediate response"""
    phone = data.get("phone")
    amount = data.get("amount")
    msg_id = data.get("id")

    if not phone or not amount:
        return

    print("💰 Loading airtime: " + str(phone) + " " +
          str(amount) + " (session: " + str(msg_id) + ")")

    # Send immediate acknowledgment
    ack_response = {
        "imei": state.imei,
        "type": "airtime_ack",
        "cmd": "airtime_ack",
        "id": msg_id,
        "status": "processing",
        "ts": int(time.time())
    }
    publish_mqtt_message(state.mqtt_topic_events, ack_response)
    print("📡 Airtime ACK sent immediately")

    # Execute airtime command
    success = load_airtime_fast(phone, amount)

    # Send final result
    airtime_response = {
        "imei": state.imei,
        "type": "airtime_response",
        "cmd": "airtime_response",
        "id": msg_id,
        "phone": phone,
        "amount": amount,
        "success": success,
        "ts": int(time.time())
    }
    try:
        if ensure_mqtt_connection():
            publish_mqtt_message(state.mqtt_topic_events, airtime_response)
            print("📡 Airtime result sent immediately via MQTT")
            led_blink(3, 0.1)
    except Exception as e:
        print("❌ Airtime response send failed: " + str(e))
        state.mqtt_connected = False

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


def publish_gps_mqtt():
    """Publish GPS data via MQTT"""
    if not ensure_mqtt_connection():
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

        publish_mqtt_message(state.mqtt_topic_gps, payload)
        print("📍 GPS published via MQTT")
        return True
    except Exception as e:
        print("❌ MQTT GPS publish failed: " + str(e))
        return False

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


def publish_sms_via_mqtt():
    """Forward received SMS via MQTT"""
    if not state.pending_sms_messages:
        return False

    if not ensure_mqtt_connection():
        print("⚠️ Cannot send SMS - MQTT not connected")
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
            publish_mqtt_message(state.mqtt_topic_events, payload)
            print("📨 SMS forwarded immediately via MQTT: " +
                  str(sms['number']))

        state.pending_sms_messages = []
        return True
    except Exception as e:
        print("❌ SMS MQTT send failed: " + str(e))
        state.mqtt_connected = False
        return False

# ===== AIRTIME FUNCTION =====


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
        result = send_ussd_ultra_fast(ussd_code)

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
    if state.mqtt_client:
        try:
            state.mqtt_client.disconnect()
        except Exception:
            pass
    print("🔌 Cleanup completed")

# ===== MAIN APPLICATION =====


def main():
    """Main application loop"""
    print("🚀 Starting A9G Tracker with MQTT and ULTRA-FAST USSD Response...")

    # Initialize hardware
    if not setup_hardware():
        print("❌ Hardware setup failed - restarting")
        time.sleep(5)
        machine.reset()

    # Initial connections
    init_gprs()
    if connect_gprs():
        mqtt_connect()
    else:
        print("⚠️ GPRS failed at startup - will retry")

    # Initialize timers
    current_time = time.time()
    state.last_heartbeat = current_time
    state.last_gps_publish = current_time
    state.last_sms_check = current_time
    state.last_health_check = current_time
    state.last_mqtt_reconnect_check = current_time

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
                mqtt_status = "connected" if state.mqtt_connected else "disconnected"
                print("📊 MQTT Status: " + mqtt_status)

            # Status LED
            led_blink(1, 0.05)

            # === MQTT CONNECTION MANAGEMENT ===
            # Ensure MQTT connection is healthy
            if not ensure_mqtt_connection():
                print("⚠️ MQTT connection not available")

            # Check for MQTT messages
            if state.mqtt_client and state.mqtt_connected:
                try:
                    state.mqtt_client.check_msg()
                except Exception as e:
                    print("❌ MQTT check_msg failed: " + str(e))
                    state.mqtt_connected = False

            # MQTT Heartbeat
            if current_time - state.last_heartbeat >= HEARTBEAT_INTERVAL:
                send_mqtt_heartbeat()
                state.last_heartbeat = current_time

            # Periodic MQTT reconnect check
            if current_time - state.last_mqtt_reconnect_check >= MQTT_RECONNECT_CHECK:
                if not state.mqtt_connected:
                    print("🔄 Periodic MQTT reconnect check - attempting reconnect")
                    mqtt_connect()
                state.last_mqtt_reconnect_check = current_time

            # === GPS PUBLISHING ===
            if current_time - state.last_gps_publish >= GPS_PUBLISH_INTERVAL:
                publish_gps_mqtt()
                state.last_gps_publish = current_time

            # === SMS PROCESSING ===
            if current_time - state.last_sms_check >= SMS_CHECK_INTERVAL:
                if read_sms():
                    publish_sms_via_mqtt()
                state.last_sms_check = current_time

            # === PERIODIC HEALTH CHECK ===
            if current_time - state.last_health_check >= HEALTH_CHECK_INTERVAL:
                if not check_mqtt_health():
                    print("⚠️ Periodic health check failed")
                    attempt_recovery()
                state.last_health_check = current_time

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
