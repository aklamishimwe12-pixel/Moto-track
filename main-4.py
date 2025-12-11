# --- main.py: Optimized with Proper A9G SMS/USSD ---
import json
import time
import machine
import cellular
import gps
import usocket as socket

# --- Hardware Watchdog ---
machine.watchdog_on(15)

# --- LED Setup ---
led = machine.Pin(27, machine.Pin.OUT, 0)

# --- Globals ---
client = None
tcp_sock = None
imei = cellular.get_imei()
print("📱 IMEI:", imei)

# --- Config ---
MQTT_HOST = "91.99.30.73"
MQTT_PORT = 1884
MQTT_USER = "moto"
MQTT_PASS = "Ikanisa@"
MQTT_TOPIC_GPS = "mototrack/" + str(imei) + "/gps"
MQTT_TOPIC_CMD = "mototrack/" + str(imei) + "/cmd"
MQTT_TOPIC_HEARTBEAT = "mototrack/" + str(imei) + "/heartbeat"

TCP_HOST = "91.99.30.73"
TCP_PORT = 7580
TCP_TIMEOUT = 5

# --- GPS Status ---
gps_ready = False
gps_start_time = time.time()

# --- Timers ---
last_heartbeat = 0
last_gps_publish = 0
last_sms_check = 0
last_tcp_heartbeat = 0  # ✅ FIXED: Now properly initialized

# --- SMS State ---
sms_received_flag = False
pending_sms_messages = []

# --- LED Blink ---
def led_blink(times=3, interval=0.1):
    for _ in range(times):
        led.value(1)
        time.sleep(interval)
        led.value(0)
        time.sleep(interval)

# --- SMS Event Handler ---
def sms_handler(evt):
    global sms_received_flag
    try:
        if evt == cellular.SMS_RECEIVED:
            print("📨 SMS received event triggered")
            sms_received_flag = True
            led_blink(2, 0.1)  # Visual indicator for SMS
        elif evt == cellular.SMS_SENT:
            print("📤 SMS sent successfully")
            led_blink(1, 0.1)  # Visual indicator for sent SMS
    except Exception as e:
        print("❌ SMS handler error:", e)

# Register SMS handler
cellular.on_sms(sms_handler)

# --- GPRS ---
def connect_gprs(apn="internet", user="", pwd=""):
    print("➡️ Connecting GPRS...")
    try:
        cellular.gprs(apn, user, pwd)
        print("✅ GPRS connected")
        return True
    except Exception as e:
        print("❌ GPRS error:", e)
        return False

# --- MQTT ---
def mqtt_connect():
    global client
    try:
        from umqtt import simple
    except Exception:
        import upip
        upip.install("micropython-umqtt.simple")
        from umqtt import simple

    try:
        c = simple.MQTTClient(
            client_id="a9g-" + str(imei),
            server=MQTT_HOST,
            port=MQTT_PORT,
            user=MQTT_USER,
            password=MQTT_PASS
        )
        c.connect()
        c.set_callback(on_cmd)
        c.subscribe(MQTT_TOPIC_CMD)
        print("✅ MQTT connected & subscribed")
        return c
    except Exception as e:
        print("❌ MQTT connection failed:", e)
        return None

# --- TCP Connection with Auto-Reconnect ---
def tcp_connect():
    global tcp_sock
    try:
        # Close existing socket if any
        if tcp_sock:
            try:
                tcp_sock.close()
            except:
                pass
            tcp_sock = None
            
        # Create new socket with proper settings
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(10)  # Connection timeout
        # ✅ FIXED: Replaced f-string with proper string formatting
        print("🔌 Attempting TCP connection to " + str(TCP_HOST) + ":" + str(TCP_PORT))
        s.connect((TCP_HOST, TCP_PORT))
        s.settimeout(0.5)  # Set shorter timeout for operations
        tcp_sock = s
        print("⚡ TCP connected to " + str(TCP_HOST) + ":" + str(TCP_PORT))
        
        # Enhanced connection announcement
        connect_msg = {
            "imei": imei,
            "type": "connection",
            "cmd": "connection",
            "ts": int(time.time()),
            "capabilities": ["ussd", "sms", "ping", "gps", "airtime"]
        }
        s.send(json.dumps(connect_msg).encode() + b"\n")
        print("✅ Connection announcement sent")
        return True
    except Exception as e:
        print("❌ TCP connection failed:", e)
        tcp_sock = None
        return False

def ensure_tcp_connection():
    """Ensure TCP connection is active, reconnect if needed"""
    global tcp_sock
    if tcp_sock is None:
        print("🔌 TCP connection lost, attempting to reconnect...")
        return tcp_connect()
    
    # Test if socket is still alive by sending a ping
    try:
        ping_msg = {
            "imei": imei,
            "type": "heartbeat",
            "cmd": "ping",
            "ts": int(time.time())
        }
        tcp_sock.send(json.dumps(ping_msg).encode() + b"\n")
        return True
    except Exception as e:
        print("❌ TCP connection test failed:", e)
        tcp_sock = None
        return tcp_connect()

# TCP heartbeat to maintain connection
def send_tcp_heartbeat():
    global tcp_sock
    if tcp_sock is None:
        print("⚠️ No TCP socket for heartbeat")
        return False
        
    try:
        heartbeat_msg = {
            "imei": imei,
            "type": "heartbeat", 
            "cmd": "ping",
            "ts": int(time.time())
        }
        tcp_sock.send(json.dumps(heartbeat_msg).encode() + b"\n")
        print("💓 TCP heartbeat sent")
        return True
    except Exception as e:
        print("❌ TCP heartbeat failed:", e)
        tcp_sock = None
        return False

# --- TCP response handler ---
tcp_buffer = b""
def tcp_check_response():
    global tcp_sock, tcp_buffer
    if tcp_sock is None:
        return
        
    try:
        # Set a short timeout for non-blocking read
        tcp_sock.settimeout(0.1)
        while True:
            try:
                chunk = tcp_sock.recv(128)
                if not chunk:
                    break
                tcp_buffer += chunk
                while b"\n" in tcp_buffer:
                    line, tcp_buffer = tcp_buffer.split(b"\n", 1)
                    if line.strip():
                        process_tcp_message(line.decode().strip())
            except socket.timeout:
                break  # No more data available
            except OSError as e:
                if e.args[0] == 110:  # ETIMEDOUT
                    break
                else:
                    raise
    except Exception as e:
        if "ETIMEDOUT" not in str(e) and "EAGAIN" not in str(e):
            print("❌ TCP read error:", e)
            tcp_sock = None

def process_tcp_message(message):
    global tcp_sock
    try:
        data = json.loads(message)
        print("✅ TCP received:", data)

        cmd = data.get("cmd")
        msg_id = data.get("id")

        if cmd == "ping":
            # Handle ping from server
            pong_response = {
                "id": msg_id,
                "cmd": "pong",
                "ts": int(time.time()),
                "imei": imei
            }
            try:
                tcp_sock.send(json.dumps(pong_response).encode() + b"\n")
                print("🔄 TCP pong sent")
                led_blink(1, 0.05)
            except Exception as e:
                print("❌ TCP pong send failed:", e)
                tcp_sock = None

        elif cmd == "ussd":
            # Handle USSD command via TCP
            code = data.get("code")
            if code:
                print("🔄 Executing USSD:", code)
                result = send_ussd(code)
                
                # Send result back via TCP
                ussd_response = {
                    "id": msg_id,
                    "cmd": "ussd_response",
                    "ussd_code": code,
                    "result": result,
                    "success": result is not None,
                    "ts": int(time.time()),
                    "imei": imei
                }
                try:
                    tcp_sock.send(json.dumps(ussd_response).encode() + b"\n")
                    print("📡 USSD result sent via TCP")
                    led_blink(2, 0.1)
                except Exception as e:
                    print("❌ USSD response send failed:", e)
                    tcp_sock = None

        elif cmd == "sms":
            # Handle SMS command via TCP
            number = data.get("number")
            message = data.get("message")
            if number and message:
                print("📤 Sending SMS to:", number)
                success = send_sms(number, message)
                
                # Send result back via TCP
                sms_response = {
                    "id": msg_id,
                    "cmd": "sms_response",
                    "number": number,
                    "success": success,
                    "ts": int(time.time()),
                    "imei": imei
                }
                try:
                    tcp_sock.send(json.dumps(sms_response).encode() + b"\n")
                    print("📡 SMS result sent via TCP")
                    led_blink(2, 0.1)
                except Exception as e:
                    print("❌ SMS response send failed:", e)
                    tcp_sock = None

        elif cmd == "airtime":
            # Handle airtime command via TCP
            phone = data.get("phone")
            amount = data.get("amount")
            if phone and amount:
                print("💰 Loading airtime:", phone, amount)
                success = load_airtime(phone, amount)
                
                # Send result back via TCP
                airtime_response = {
                    "id": msg_id,
                    "cmd": "airtime_response", 
                    "phone": phone,
                    "amount": amount,
                    "success": success,
                    "ts": int(time.time()),
                    "imei": imei
                }
                try:
                    tcp_sock.send(json.dumps(airtime_response).encode() + b"\n")
                    print("📡 Airtime result sent via TCP")
                    led_blink(3, 0.1)
                except Exception as e:
                    print("❌ Airtime response send failed:", e)
                    tcp_sock = None

    except Exception as e:
        print("❌ TCP message processing error:", e)

# --- GPS ---
def init_gps():
    global gps_ready, gps_start_time
    try:
        print("🛰️ Starting GPS...")
        gps.on()
        gps_ready = True
        gps_start_time = time.time()
        print("✅ GPS started")
        return True
    except Exception as e:
        print("❌ GPS init error:", e)
        gps_ready = False
        return False

def get_gps_data():
    global gps_ready
    if not gps_ready:
        if not init_gps():
            return None, None, None, False

    for attempt in range(3):
        try:
            loc = gps.get_location()
            sats = gps.get_satellites()
            # ✅ FIXED: Replaced f-string with proper string formatting
            print("🛰️ GPS attempt " + str(attempt+1) + ": loc=" + str(loc) + ", sats=" + str(sats))

            if loc and len(loc) == 2 and loc[0] is not None and loc[1] is not None:
                lat, lon = float(loc[0]), float(loc[1])
                sats_count = {
                    "used": sats[0] if sats else 0,
                    "visible": sats[1] if sats and len(sats) > 1 else 0
                }
                return lat, lon, sats_count, True
            time.sleep(1)
        except Exception as e:
            # ✅ FIXED: Replaced f-string with proper string formatting
            print("❌ GPS read error (attempt " + str(attempt+1) + "): " + str(e))
            time.sleep(1)
    return None, None, None, False

# --- MQTT Heartbeat ---
def send_mqtt_heartbeat():
    global client
    if not client:
        return False
        
    try:
        payload = {
            "imei": imei,
            "ts": int(time.time()),
            "type": "heartbeat"
        }
        try:
            payload["battery"] = cellular.battery_level()
            payload["signal"] = cellular.signal_strength()
        except Exception:
            pass

        client.publish(MQTT_TOPIC_HEARTBEAT, json.dumps(payload))
        print("💓 MQTT heartbeat sent")
        return True
    except Exception as e:
        print("❌ MQTT heartbeat failed:", e)
        return False

# --- Proper A9G SMS Functionalities ---
def send_sms(number, message):
    try:
        # Using A9G's proper SMS class
        sms = cellular.SMS(number, message)
        sms.send()
        print("📤 SMS sent to " + str(number))
        return True
    except Exception as e:
        print("❌ SMS send failed:", e)
        return False

def read_sms():
    """Read new SMS messages using proper A9G method"""
    global sms_received_flag, pending_sms_messages
    
    if not sms_received_flag:
        return False
        
    try:
        print("📨 Reading new SMS messages...")
        # Get list of SMS messages
        sms_list = cellular.SMS.list()
        
        if not sms_list:
            sms_received_flag = False
            return False
            
        print("Found " + str(len(sms_list)) + " SMS messages")
        
        # Process new messages
        for sms in sms_list:
            try:
                # Extract SMS data - format depends on A9G firmware
                if isinstance(sms, tuple) and len(sms) >= 2:
                    # Format: (number, message, ...)
                    sms_data = {
                        "number": sms[0],
                        "message": sms[1],
                        "timestamp": int(time.time())
                    }
                elif isinstance(sms, dict):
                    # Format: {number: xxx, message: xxx, ...}
                    sms_data = {
                        "number": sms.get('number', 'Unknown'),
                        "message": sms.get('message', ''),
                        "timestamp": sms.get('timestamp', int(time.time()))
                    }
                else:
                    # Unknown format, convert to string
                    sms_data = {
                        "number": "Unknown", 
                        "message": str(sms),
                        "timestamp": int(time.time())
                    }
                
                pending_sms_messages.append(sms_data)
                print("📨 Queued SMS from:", sms_data["number"])
                
            except Exception as e:
                print("❌ Error processing SMS:", e)
                continue
        
        # Reset flag after reading
        sms_received_flag = False
        return len(pending_sms_messages) > 0
        
    except Exception as e:
        print("❌ SMS read failed:", e)
        sms_received_flag = False
        return False

def publish_sms_via_tcp():
    """Publish buffered SMS messages via TCP"""
    global tcp_sock, pending_sms_messages
    
    if not pending_sms_messages:
        return False
        
    # Ensure TCP connection for SMS
    if not ensure_tcp_connection():
        print("❌ Cannot publish SMS - TCP not connected")
        return False

    try:
        for sms in pending_sms_messages:
            payload = {
                "imei": imei,
                "type": "sms_received",
                "from": sms["number"],
                "message": sms["message"],
                "timestamp": sms["timestamp"]
            }
            tcp_sock.send(json.dumps(payload).encode() + b"\n")
            print("📨 SMS forwarded via TCP:", sms["number"])
        
        # Clear buffer after successful send
        pending_sms_messages = []
        return True
    except Exception as e:
        print("❌ SMS TCP send failed:", e)
        tcp_sock = None
        return False

# --- Proper A9G USSD Functionalities ---
def send_ussd(code):
    try:
        # Using A9G's proper USSD function
        result = cellular.ussd(code)
        print("🔄 USSD executed: " + str(code) + " -> " + str(result))
        return result
    except Exception as e:
        print("❌ USSD failed:", e)
        return None

# --- Airtime Functionality via Proper USSD ---
def load_airtime(phone_number, amount):
    """Load airtime using carrier-specific USSD codes"""
    try:
        # Use appropriate USSD code for airtime
        # Tanzania carriers typically use *140* format
        ussd_code = "*140*1*" + str(phone_number) + "*" + str(amount) + "#"
        print("💰 Airtime USSD:", ussd_code)
        
        result = send_ussd(ussd_code)
        success = result is not None
        
        print("💰 Airtime result:", "Success" if success else "Failed")
        return success
        
    except Exception as e:
        print("❌ Airtime failed:", e)
        return False

# --- MQTT command handler ---
def on_cmd(topic, msg):
    try:
        data = json.loads(msg.decode())
        print("📨 MQTT received:", data)
        cmd = data.get("cmd")
        
        if cmd == "ping":
            print("🔄 Ping received (MQTT)")
            led_blink(2, 0.1)
            
    except Exception as e:
        print("❌ MQTT command error:", e)

# --- MQTT GPS publish ---
def publish_gps_mqtt():
    if not client:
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
            "imei": imei,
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

        client.publish(MQTT_TOPIC_GPS, json.dumps(payload))
        print("📍 GPS published via MQTT")
        return True
    except Exception as e:
        print("❌ MQTT GPS publish failed:", e)
        return False

# --- Main loop ---
def main():
    global client, last_heartbeat, last_gps_publish, last_sms_check, last_tcp_heartbeat
    
    # Initialize SMS handler first
    print("📱 Initializing A9G SMS handler...")
    
    init_gps()
    if connect_gprs():
        client = mqtt_connect()
        # ✅ FIXED: Initialize TCP connection at startup
        print("🔄 Establishing initial TCP connection...")
        tcp_connect()
    else:
        print("⚠️ GPRS failed at startup - will retry")

    current_time = time.time()
    last_heartbeat = current_time
    last_gps_publish = current_time
    last_sms_check = current_time
    last_tcp_heartbeat = current_time  # ✅ FIXED: Now properly initialized

    cycle_count = 0

    try:
        while True:
            try:
                machine.watchdog_reset()
            except Exception:
                pass

            current_time = time.time()
            cycle_count += 1
            if cycle_count % 20 == 0:  # Reduce console spam
                print("🔁 Cycle " + str(cycle_count))
            led_blink(1, 0.05)

            # ✅ FIXED: TCP heartbeat every 30 seconds
            if current_time - last_tcp_heartbeat >= 30:
                if send_tcp_heartbeat():
                    last_tcp_heartbeat = current_time
                else:
                    print("⚠️ TCP heartbeat failed, will attempt reconnect")

            # Reconnect MQTT if needed
            if client is None:
                if connect_gprs():
                    client = mqtt_connect()
                    time.sleep(2)

            # Reconnect TCP if needed (additional safety)
            if tcp_sock is None and cycle_count % 10 == 0:  # Attempt every 10 cycles
                print("🔄 Periodic TCP connection check...")
                ensure_tcp_connection()

            # MQTT message processing
            if client:
                try:
                    client.check_msg()
                except Exception as e:
                    print("❌ MQTT check failed:", e)
                    client = None

            # 1. MQTT Heartbeat every 5 seconds
            if current_time - last_heartbeat >= 5:
                if send_mqtt_heartbeat():
                    last_heartbeat = current_time

            # 2. GPS data every 2 seconds via MQTT
            if current_time - last_gps_publish >= 2:
                if publish_gps_mqtt():
                    last_gps_publish = current_time

            # 3. SMS check (triggered by event) via TCP
            if current_time - last_sms_check >= 10:  # Check every 10 seconds
                if read_sms():
                    publish_sms_via_tcp()
                last_sms_check = current_time

            # 4. TCP message processing
            tcp_check_response()

            time.sleep(0.5)

    except KeyboardInterrupt:
        print("🔌 KeyboardInterrupt - stopping")
    finally:
        try:
            gps.off()
        except Exception:
            pass
        if client:
            try:
                client.disconnect()
            except Exception:
                pass
        if tcp_sock:
            try:
                tcp_sock.close()
            except Exception:
                pass
        print("🔌 Tracker stopped")

if __name__ == "__main__":
    main()
