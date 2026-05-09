#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
 
import dbus
import dbus.exceptions
import dbus.mainloop.glib
import dbus.service
 
import array
import ipaddress
import json
try:
  from gi.repository import GObject,GLib
except ImportError:
  import gobject as GObject
import sys
import os
import shutil
import socket
import time
import subprocess
import threading
from urllib.parse import parse_qs
 
from random import randint
 
mainloop = None
exit_requested = False
DEFAULT_WIFI_RESCAN_LIMIT = 1
DEFAULT_SUCCESS_EXIT_DELAY_MS = 1500
DEFAULT_SUCCESS_SOUND_FILE = 'music/success.WAV'
DEFAULT_FAILURE_SOUND_FILE = 'music/failure.wav'
 
BLUEZ_SERVICE_NAME = 'org.bluez'
GATT_MANAGER_IFACE = 'org.bluez.GattManager1'
DBUS_OM_IFACE =      'org.freedesktop.DBus.ObjectManager'
DBUS_PROP_IFACE =    'org.freedesktop.DBus.Properties'
 
GATT_SERVICE_IFACE = 'org.bluez.GattService1'
GATT_CHRC_IFACE =    'org.bluez.GattCharacteristic1'
GATT_DESC_IFACE =    'org.bluez.GattDescriptor1'
 
LE_ADVERTISING_MANAGER_IFACE = 'org.bluez.LEAdvertisingManager1'
LE_ADVERTISEMENT_IFACE = 'org.bluez.LEAdvertisement1'
 
class InvalidArgsException(dbus.exceptions.DBusException):
    _dbus_error_name = 'org.freedesktop.DBus.Error.InvalidArgs'
 
class NotSupportedException(dbus.exceptions.DBusException):
    _dbus_error_name = 'org.bluez.Error.NotSupported'
 
class NotPermittedException(dbus.exceptions.DBusException):
    _dbus_error_name = 'org.bluez.Error.NotPermitted'
 
class InvalidValueLengthException(dbus.exceptions.DBusException):
    _dbus_error_name = 'org.bluez.Error.InvalidValueLength'
 
class FailedException(dbus.exceptions.DBusException):
    _dbus_error_name = 'org.bluez.Error.Failed'


def bytes_to_dbus_value(raw):
    return [dbus.Byte(c) for c in raw]


def try_decode_hex_payload(raw):
    try:
        text = raw.decode('ascii').strip()
    except UnicodeError:
        return None

    compact = text.replace('0x', '').replace('0X', '')
    for separator in (' ', ':', '-', '\n', '\r', '\t'):
        compact = compact.replace(separator, '')

    if not compact or len(compact) % 2 != 0:
        return None

    if not all(c in '0123456789abcdefABCDEF' for c in compact):
        return None

    try:
        return bytes.fromhex(compact)
    except ValueError:
        return None


def decode_hex_payload(raw):
    decoded = try_decode_hex_payload(raw)
    if decoded is not None:
        return decoded
    return raw


def is_hex_exit_payload(raw):
    decoded = try_decode_hex_payload(raw)
    if decoded is None:
        return False
    try:
        return decoded.decode('utf-8-sig').strip().lower() == 'exit'
    except UnicodeError:
        return False


def is_plain_exit_payload(raw):
    try:
        return raw.decode('utf-8-sig').strip().lower() == 'exit'
    except UnicodeError:
        return False


def is_exit_payload(raw):
    return is_hex_exit_payload(raw) or is_plain_exit_payload(raw)


def format_received_text(raw):
    try:
        return raw.decode('utf-8-sig')
    except UnicodeError:
        return f"<non-utf8 payload: {raw.hex()}>"


def quit_mainloop():
    if mainloop is not None:
        mainloop.quit()
    return False


def request_ble_server_exit():
    global exit_requested
    exit_requested = True
    return quit_mainloop()


def env_flag(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def env_int(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default
 
 
class Application(dbus.service.Object):
    """
    org.bluez.GattApplication1 interface implementation
    """
    def __init__(self, bus):
        self.path = '/'
        self.services = []
        dbus.service.Object.__init__(self, bus, self.path)
        self.add_service(WifiService(bus, 0))
        # 保留原有的其他服务
 
    def get_path(self):
        return dbus.ObjectPath(self.path)
 
    def add_service(self, service):
        self.services.append(service)
 
    @dbus.service.method(DBUS_OM_IFACE, out_signature='a{oa{sa{sv}}}')
    def GetManagedObjects(self):
        response = {}
        print('GetManagedObjects')
 
        for service in self.services:
            response[service.get_path()] = service.get_properties()
            chrcs = service.get_characteristics()
            for chrc in chrcs:
                response[chrc.get_path()] = chrc.get_properties()
                descs = chrc.get_descriptors()
                for desc in descs:
                    response[desc.get_path()] = desc.get_properties()
 
        return response
 
 
class Service(dbus.service.Object):
    """
    org.bluez.GattService1 interface implementation
    """
    PATH_BASE = '/org/bluez/example/service'
 
    def __init__(self, bus, index, uuid, primary):
        self.path = self.PATH_BASE + str(index)
        self.bus = bus
        self.uuid = uuid
        self.primary = primary
        self.characteristics = []
        dbus.service.Object.__init__(self, bus, self.path)
 
    def get_properties(self):
        return {
                GATT_SERVICE_IFACE: {
                        'UUID': self.uuid,
                        'Primary': self.primary,
                        'Characteristics': dbus.Array(
                                self.get_characteristic_paths(),
                                signature='o')
                }
        }
 
    def get_path(self):
        return dbus.ObjectPath(self.path)
 
    def add_characteristic(self, characteristic):
        self.characteristics.append(characteristic)
 
    def get_characteristic_paths(self):
        result = []
        for chrc in self.characteristics:
            result.append(chrc.get_path())
        return result
 
    def get_characteristics(self):
        return self.characteristics
 
    @dbus.service.method(DBUS_PROP_IFACE,
                         in_signature='s',
                         out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != GATT_SERVICE_IFACE:
            raise InvalidArgsException()
 
        return self.get_properties()[GATT_SERVICE_IFACE]
 
 
class Characteristic(dbus.service.Object):
    """
    org.bluez.GattCharacteristic1 interface implementation
    """
    def __init__(self, bus, index, uuid, flags, service):
        self.path = service.path + '/char' + str(index)
        self.bus = bus
        self.uuid = uuid
        self.service = service
        self.flags = flags
        self.descriptors = []
        dbus.service.Object.__init__(self, bus, self.path)
 
    def get_properties(self):
        return {
                GATT_CHRC_IFACE: {
                        'Service': self.service.get_path(),
                        'UUID': self.uuid,
                        'Flags': self.flags,
                        'Descriptors': dbus.Array(
                                self.get_descriptor_paths(),
                                signature='o')
                }
        }
 
    def get_path(self):
        return dbus.ObjectPath(self.path)
 
    def add_descriptor(self, descriptor):
        self.descriptors.append(descriptor)
 
    def get_descriptor_paths(self):
        result = []
        for desc in self.descriptors:
            result.append(desc.get_path())
        return result
 
    def get_descriptors(self):
        return self.descriptors
 
    @dbus.service.method(DBUS_PROP_IFACE,
                         in_signature='s',
                         out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != GATT_CHRC_IFACE:
            raise InvalidArgsException()
 
        return self.get_properties()[GATT_CHRC_IFACE]
 
    @dbus.service.method(GATT_CHRC_IFACE,
                        in_signature='a{sv}',
                        out_signature='ay')
    def ReadValue(self, options):
        print('Default ReadValue called, returning error')
        raise NotSupportedException()
 
    @dbus.service.method(GATT_CHRC_IFACE, in_signature='aya{sv}')
    def WriteValue(self, value, options):
        print('Default WriteValue called, returning error')
        raise NotSupportedException()
 
    @dbus.service.method(GATT_CHRC_IFACE)
    def StartNotify(self):
        print('Default StartNotify called, returning error')
        raise NotSupportedException()
 
    @dbus.service.method(GATT_CHRC_IFACE)
    def StopNotify(self):
        print('Default StopNotify called, returning error')
        raise NotSupportedException()
 
    @dbus.service.signal(DBUS_PROP_IFACE,
                         signature='sa{sv}as')
    def PropertiesChanged(self, interface, changed, invalidated):
        pass
 
 
class Descriptor(dbus.service.Object):
    """
    org.bluez.GattDescriptor1 interface implementation
    """
    def __init__(self, bus, index, uuid, flags, characteristic):
        self.path = characteristic.path + '/desc' + str(index)
        self.bus = bus
        self.uuid = uuid
        self.flags = flags
        self.chrc = characteristic
        dbus.service.Object.__init__(self, bus, self.path)
 
    def get_properties(self):
        return {
                GATT_DESC_IFACE: {
                        'Characteristic': self.chrc.get_path(),
                        'UUID': self.uuid,
                        'Flags': self.flags,
                }
        }
 
    def get_path(self):
        return dbus.ObjectPath(self.path)
 
    @dbus.service.method(DBUS_PROP_IFACE,
                         in_signature='s',
                         out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != GATT_DESC_IFACE:
            raise InvalidArgsException()
 
        return self.get_properties()[GATT_DESC_IFACE]
 
    @dbus.service.method(GATT_DESC_IFACE,
                        in_signature='a{sv}',
                        out_signature='ay')
    def ReadValue(self, options):
        print ('Default ReadValue called, returning error')
        raise NotSupportedException()
 
    @dbus.service.method(GATT_DESC_IFACE, in_signature='aya{sv}')
    def WriteValue(self, value, options):
        print('Default WriteValue called, returning error')
        raise NotSupportedException()
 
 
########################################
# WiFi Provisioning Service and Chars  #
########################################

# In-memory buffer for received WiFi credentials
wifi_config_buffer = {
    'ssid_bytes': bytearray(),
    'password_bytes': bytearray(),
    'ssid': '',
    'password': '',
    'last_payload_bytes': bytearray(),
    'last_connection_status': '',
    'last_ip': ''
}


def _first_present(mapping, keys):
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def parse_wifi_config_payload(raw):
    """
    Parse a single BLE packet containing WiFi credentials.

    Preferred payload:
        {"ssid":"your-wifi","password":"your-password"}

    Also accepts common lightweight formats for easier frontend testing:
        ssid=your-wifi&password=your-password
        your-wifi\\0your-password
        your-wifi\\nyour-password
        your-wifi,your-password
    """
    if len(raw) > 1024:
        raise ValueError("WiFi config payload is too large")

    try:
        text = raw.decode('utf-8-sig').strip()
    except UnicodeError:
        raise ValueError("WiFi config payload must be UTF-8 encoded")

    if not text:
        raise ValueError("WiFi config payload is empty")

    ssid = None
    password = ''

    if text.startswith('{'):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid WiFi config JSON: {exc.msg}")

        if not isinstance(data, dict):
            raise ValueError("WiFi config JSON must be an object")

        ssid = _first_present(data, ('ssid', 'wifi', 'wifiName', 'name'))
        password = _first_present(data, ('password', 'pwd', 'pass'))
        if password is None:
            password = ''
    elif text.startswith('['):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid WiFi config JSON: {exc.msg}")

        if not isinstance(data, list) or len(data) < 2:
            raise ValueError("WiFi config array must contain ssid and password")

        ssid, password = data[0], data[1]
    elif '=' in text and '&' in text:
        data = parse_qs(text, keep_blank_values=True)
        ssid_values = _first_present(data, ('ssid', 'wifi', 'wifiName', 'name'))
        password_values = _first_present(data, ('password', 'pwd', 'pass'))
        ssid = ssid_values[0] if ssid_values else None
        password = password_values[0] if password_values else ''
    else:
        for separator in ('\0', '\n', '|', ','):
            if separator in text:
                ssid, password = text.split(separator, 1)
                break

    if not isinstance(ssid, str) or not ssid.strip():
        raise ValueError("WiFi SSID is required")

    if password is None:
        password = ''
    if not isinstance(password, str):
        password = str(password)

    return ssid.strip(), password

class WifiService(Service):
    """
    Custom WiFi provisioning service.
    """
    WIFI_SVC_UUID = '12345678-1234-5678-1234-56789abcde00'

    def __init__(self, bus, index):
        Service.__init__(self, bus, index, self.WIFI_SVC_UUID, True)
        # Internal buffers
        self.ssid_bytes = bytearray()
        self.password_bytes = bytearray()
        self.ssid = ''
        self.password = ''
        self.connect_thread = None

        self.status_char = WifiStatusCharacteristic(bus, 1, self)
        
        self.add_characteristic(WifiConfigCharacteristic(bus, 0, self))
        self.add_characteristic(self.status_char)

    def send_log(self, message):
        """
        辅助函数：在本地终端打印日志。
        """
        print(f"[System Log] {message}", flush=True) # 在本地终端打印

    def update_status(self, success, message):
        wifi_config_buffer['last_connection_status'] = message
        if success:
            wifi_config_buffer['last_ip'] = message

        if self.status_char:
            if threading.current_thread() is threading.main_thread():
                self.status_char.update_status(success, message)
            else:
                GLib.idle_add(self.status_char.update_status, success, message)

    def request_exit(self):
        message = "Exit command received, stopping BLE server"
        self.send_log(message)
        GLib.idle_add(request_ble_server_exit)

    def request_exit_after_success(self, ssid, delay_ms=None):
        if delay_ms is None:
            delay_ms = max(
                0,
                env_int(
                    'BLE_SUCCESS_EXIT_DELAY_MS',
                    DEFAULT_SUCCESS_EXIT_DELAY_MS))
        message = (
            f"WiFi provisioning succeeded for {ssid}, "
            f"stopping BLE server after {delay_ms}ms")
        self.send_log(message)
        GLib.timeout_add(delay_ms, request_ble_server_exit)

    def play_sound(self, sound_file, label):
        if not os.path.isabs(sound_file):
            sound_file = os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                sound_file)

        if not os.path.exists(sound_file):
            self.send_log(f"Warning: {label} sound not found: {sound_file}")
            return

        aplay = shutil.which('aplay')
        if not aplay:
            self.send_log("Warning: aplay not found, cannot play sound")
            return

        try:
            subprocess.run(
                [aplay, sound_file],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10)
            self.send_log(f"Played {label} sound: {sound_file}")
        except subprocess.TimeoutExpired:
            self.send_log(f"Warning: timed out playing {label} sound: {sound_file}")
        except OSError as exc:
            self.send_log(f"Warning: failed to play {label} sound: {exc}")

    def play_success_sound(self):
        self.play_sound(
            os.environ.get('BLE_SUCCESS_SOUND_FILE', DEFAULT_SUCCESS_SOUND_FILE),
            'success')

    def play_failure_sound(self):
        self.play_sound(
            os.environ.get('BLE_FAILURE_SOUND_FILE', DEFAULT_FAILURE_SOUND_FILE),
            'failure')

    def fail_wifi_connection(self, message):
        self.update_status(False, message)
        self.send_log(message)
        self.play_failure_sound()

    def save_wifi_config(self, raw, ssid, password):
        self.ssid_bytes = bytearray(ssid.encode('utf-8'))
        self.password_bytes = bytearray(password.encode('utf-8'))
        self.ssid = ssid
        self.password = password

        wifi_config_buffer['last_payload_bytes'] = bytearray(raw)
        wifi_config_buffer['ssid_bytes'] = bytearray(self.ssid_bytes)
        wifi_config_buffer['password_bytes'] = bytearray(self.password_bytes)
        wifi_config_buffer['ssid'] = ssid
        wifi_config_buffer['password'] = password

    def connect_wifi_async(self, ssid, password):
        if self.connect_thread and self.connect_thread.is_alive():
            message = f"WiFi connection is already in progress for {self.ssid or ssid}"
            self.update_status(False, message)
            self.send_log(message)
            return

        self.connect_thread = threading.Thread(
            target=self._connect_wifi,
            args=(ssid, password),
            daemon=True)
        self.connect_thread.start()

    def _connect_wifi(self, ssid, password):
        self.send_log(f"Connecting to WiFi: {ssid}")
        self.update_status(False, f"WiFi connection is in progress for {ssid}")

        nmcli = shutil.which('nmcli')
        if not nmcli:
            err_msg = "Error: nmcli not found, cannot connect WiFi"
            self.fail_wifi_connection(err_msg)
            return

        if not self.ensure_wifi_profile(nmcli, ssid, password):
            self.send_log(
                f"Warning: failed to save WiFi profile for {ssid} before scan")

        if not self.wait_for_ssid(nmcli, ssid):
            err_msg = f"Error: WiFi SSID '{ssid}' not found after scan"
            self.fail_wifi_connection(err_msg)
            return

        cmd = [nmcli, 'device', 'wifi', 'connect', ssid]
        if password:
            cmd.extend(['password', password])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=60)
        except subprocess.TimeoutExpired:
            err_msg = f"Error: WiFi connection timed out for {ssid}"
            self.fail_wifi_connection(err_msg)
            return
        except OSError as exc:
            err_msg = f"Error: failed to run nmcli: {exc}"
            self.fail_wifi_connection(err_msg)
            return

        output = (result.stdout or result.stderr or '').strip()
        if result.returncode == 0:
            ip_address = self.wait_for_current_ip(nmcli)
            if ip_address:
                self.play_success_sound()
                self.send_log(f"WiFi connected: {ssid}, ip={ip_address}")
                self.request_exit_after_success(ssid)
            else:
                err_msg = f"Error: WiFi connected but no IPv4 address found for {ssid}"
                self.fail_wifi_connection(err_msg)
            if output:
                self.send_log(output)
        else:
            err_msg = f"Error: WiFi connection failed for {ssid}: {output}"
            self.fail_wifi_connection(err_msg)

    def ensure_wifi_profile(self, nmcli, ssid, password):
        con_name = self.wifi_profile_name(ssid)

        try:
            existing = subprocess.run(
                [nmcli, '-t', '-f', 'NAME', 'connection', 'show', con_name],
                capture_output=True,
                text=True,
                timeout=5)
        except (subprocess.TimeoutExpired, OSError) as exc:
            self.send_log(f"Warning: failed to check WiFi profile: {exc}")
            return False

        if existing.returncode != 0:
            try:
                created = subprocess.run(
                    [
                        nmcli, 'connection', 'add',
                        'type', 'wifi',
                        'ifname', '*',
                        'con-name', con_name,
                        'ssid', ssid,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10)
            except (subprocess.TimeoutExpired, OSError) as exc:
                self.send_log(f"Warning: failed to create WiFi profile: {exc}")
                return False

            if created.returncode != 0:
                output = (created.stdout or created.stderr or '').strip()
                self.send_log(f"Warning: failed to create WiFi profile: {output}")
                return False

        modify_cmd = [
            nmcli, 'connection', 'modify', con_name,
            'connection.autoconnect', 'yes',
            'connection.autoconnect-priority', '100',
            '802-11-wireless.ssid', ssid,
        ]
        if password:
            modify_cmd.extend([
                '802-11-wireless-security.key-mgmt', 'wpa-psk',
                '802-11-wireless-security.psk', password,
            ])

        try:
            modified = subprocess.run(
                modify_cmd,
                capture_output=True,
                text=True,
                timeout=10)
        except (subprocess.TimeoutExpired, OSError) as exc:
            self.send_log(f"Warning: failed to update WiFi profile: {exc}")
            return False

        if modified.returncode != 0:
            output = (modified.stdout or modified.stderr or '').strip()
            self.send_log(f"Warning: failed to update WiFi profile: {output}")
            return False

        self.send_log(f"WiFi profile saved for SSID: {ssid}")
        return True

    def wifi_profile_name(self, ssid):
        safe_ssid = ''.join(
            char if char.isalnum() or char in (' ', '_', '-') else '_'
            for char in ssid)
        safe_ssid = safe_ssid.strip() or 'wifi'
        return f"ble-{safe_ssid}"[:128]

    def wait_for_ssid(self, nmcli, ssid):
        self.send_log(f"Scanning WiFi for SSID: {ssid}")
        rescan_limit = max(0, env_int('BLE_WIFI_RESCAN_LIMIT', DEFAULT_WIFI_RESCAN_LIMIT))

        if self.ssid_visible(nmcli, ssid, rescan=False):
            self.send_log(f"SSID found: {ssid}")
            return True

        for rescan_count in range(1, rescan_limit + 1):
            self.send_log(
                f"Active WiFi rescan {rescan_count}/{rescan_limit} for SSID: {ssid}")
            self.enable_wifi_radio(nmcli)
            if self.ssid_visible(nmcli, ssid, rescan=True):
                self.send_log(f"SSID found: {ssid}")
                return True

        return False

    def enable_wifi_radio(self, nmcli):
        try:
            subprocess.run(
                [nmcli, 'radio', 'wifi', 'on'],
                capture_output=True,
                text=True,
                timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            return False

        return True

    def ssid_visible(self, nmcli, ssid, rescan=False):
        rescan_value = 'yes' if rescan else 'no'
        try:
            result = subprocess.run(
                [nmcli, '-g', 'SSID', 'device', 'wifi', 'list', '--rescan', rescan_value],
                capture_output=True,
                text=True,
                timeout=10)
        except (subprocess.TimeoutExpired, OSError):
            return False

        if result.returncode != 0:
            return False

        return any(line.strip() == ssid for line in result.stdout.splitlines())

    def wait_for_current_ip(self, nmcli=None, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            ip_address = self.get_current_ip(nmcli)
            if ip_address:
                return ip_address
            time.sleep(1)
        return ''

    def get_current_ip(self, nmcli=None):
        nmcli = nmcli or shutil.which('nmcli')
        if nmcli:
            return self.get_nmcli_wifi_ip(nmcli)

        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(('8.8.8.8', 80))
                ip_address = sock.getsockname()[0]
                if ip_address and not ip_address.startswith('127.'):
                    return ip_address
        except OSError:
            pass

        return ''

    def get_nmcli_wifi_ip(self, nmcli):
        try:
            status = subprocess.run(
                [nmcli, '-t', '-f', 'DEVICE,TYPE,STATE', 'device', 'status'],
                capture_output=True,
                text=True,
                timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            return ''

        if status.returncode != 0:
            return ''

        for line in status.stdout.splitlines():
            parts = line.split(':')
            if len(parts) < 3:
                continue
            device, dev_type, state = parts[0], parts[1], parts[2]
            if dev_type != 'wifi' or state != 'connected':
                continue

            try:
                addr = subprocess.run(
                    [nmcli, '-g', 'IP4.ADDRESS', 'device', 'show', device],
                    capture_output=True,
                    text=True,
                    timeout=5)
            except (subprocess.TimeoutExpired, OSError):
                continue

            if addr.returncode != 0:
                continue

            for addr_line in addr.stdout.splitlines():
                ip_address = addr_line.strip().split('/')[0]
                if ip_address:
                    return ip_address

        return ''

    def get_readable_status(self):
        ip_address = self.get_current_ip()
        if ip_address:
            self.update_status(True, ip_address)
            return True, ip_address

        message = wifi_config_buffer.get('last_connection_status') or 'Error: no active IPv4 address'
        self.update_status(False, message)
        return False, message


class WifiStatusCharacteristic(Characteristic):
    """
    当前 WiFi IP / 连接状态特征值。
    Read/Notify 返回二进制字节：
    成功为 0x01 + 4 字节 IPv4；失败为 0x00 + 1 字节错误码。
    UUID: ...e04
    """
    STATUS_CHRC_UUID = '12345678-1234-5678-1234-56789abcde04'
    STATUS_FAIL = 0
    STATUS_SUCCESS = 1
    ERROR_UNKNOWN = 0
    ERROR_SSID_NOT_FOUND = 1
    ERROR_CONNECTION_TIMEOUT = 2
    ERROR_PASSWORD_WRONG = 3
    ERROR_NMCLI_RUN_FAILED = 4
    ERROR_CONNECTED_NO_IPV4 = 5
    ERROR_CONNECTION_FAILED = 6
    ERROR_INVALID_IPV4 = 7
    ERROR_CONNECTION_IN_PROGRESS = 8
    ERROR_INVALID_WIFI_CONFIG = 9

    def __init__(self, bus, index, service):
        Characteristic.__init__(
            self, bus, index,
            self.STATUS_CHRC_UUID,
            ['read', 'notify'],
            service)
        self.success = False
        self.message = 'Not connected'
        self.notifying = False

    def get_properties(self):
        properties = Characteristic.get_properties(self)
        properties[GATT_CHRC_IFACE]['Notifying'] = dbus.Boolean(self.notifying)
        return properties

    def _pack_value(self, success, message):
        if success:
            try:
                ip_payload = ipaddress.IPv4Address(message).packed
            except ValueError:
                return self._pack_value(False, "Error: invalid IPv4 address")
            return bytes_to_dbus_value(bytes([self.STATUS_SUCCESS]) + ip_payload)

        return bytes_to_dbus_value(
            bytes([self.STATUS_FAIL, self._error_code_for_message(message)]))

    def _error_code_for_message(self, message):
        text = str(message)
        lower_text = text.lower()
        if "not found after rescan" in text or "not found after scan" in text:
            return self.ERROR_SSID_NOT_FOUND
        if "connection timed out" in text:
            return self.ERROR_CONNECTION_TIMEOUT
        if (
                "password" in lower_text
                or "secret" in lower_text
                or "authentication" in lower_text
                or "auth" in lower_text):
            return self.ERROR_PASSWORD_WRONG
        if "failed to run nmcli" in text:
            return self.ERROR_NMCLI_RUN_FAILED
        if "connected but no IPv4 address" in text:
            return self.ERROR_CONNECTED_NO_IPV4
        if "connection failed" in text:
            return self.ERROR_CONNECTION_FAILED
        if "invalid IPv4 address" in text:
            return self.ERROR_INVALID_IPV4
        if "already in progress" in text:
            return self.ERROR_CONNECTION_IN_PROGRESS
        if "WiFi config" in text:
            return self.ERROR_INVALID_WIFI_CONFIG
        return self.ERROR_UNKNOWN

    def _current_value(self):
        return dbus.Array(
            self._pack_value(self.success, self.message),
            signature='y')

    def _format_value(self, value):
        return ' '.join(f'{int(byte):02x}' for byte in value)

    def _log_value(self, action, value):
        self.service.send_log(
            f"BLE status {action}: {self._format_value(value)}")

    def _notify_value(self, changed):
        value = self._current_value()
        self._log_value('notify', value)
        self.PropertiesChanged(
            GATT_CHRC_IFACE,
            dict(changed, Value=value),
            [])

    def update_status(self, success, message):
        self.success = bool(success)
        self.message = message
        if self.notifying:
            self._notify_value({})
        return False

    def ReadValue(self, options):
        success, message = self.service.get_readable_status()
        value = self._pack_value(success, message)
        self._log_value('read', value)
        return value

    def StartNotify(self):
        if self.notifying:
            return

        self.notifying = True
        self._notify_value({'Notifying': dbus.Boolean(True)})

    def StopNotify(self):
        if not self.notifying:
            return

        self.notifying = False
        self.PropertiesChanged(
            GATT_CHRC_IFACE,
            {'Notifying': dbus.Boolean(False)},
            [])


class WifiConfigCharacteristic(Characteristic):
    """
    WiFi 配置写入特征值。
    前端一次性写入包含 SSID 和密码的数据包，推荐写入 UTF-8 payload 的十六进制字符串。
    UUID: ...e01
    """
    CONFIG_CHRC_UUID = '12345678-1234-5678-1234-56789abcde01'

    def __init__(self, bus, index, service):
        Characteristic.__init__(
            self, bus, index,
            self.CONFIG_CHRC_UUID,
            ['write'],
            service)

    def WriteValue(self, value, options):
        # value 是 dbus.Byte 的数组
        received = bytes(list(value))
        raw = decode_hex_payload(received)
        self.service.send_log(
            f"BLE message received: {format_received_text(raw)}")

        if is_exit_payload(received):
            self.service.send_log("BLE exit command received")
            self.service.request_exit()
            return
        
        try:
            ssid, password = parse_wifi_config_payload(raw)
        except ValueError as exc:
            err_msg = f"Error: {exc}"
            self.service.fail_wifi_connection(err_msg)
            raise FailedException(err_msg)

        self.service.save_wifi_config(raw, ssid, password)
        self.service.send_log(
            f"WiFi config received: ssid={ssid}, password_len={len(password)}")
        self.service.connect_wifi_async(ssid, password)


########################################
# Other Services (Original)            #
########################################
 

class Advertisement(dbus.service.Object):
    PATH_BASE = '/org/bluez/example/advertisement'

    def __init__(self, bus, index, advertising_type):
        self.path = self.PATH_BASE + str(index)
        self.bus = bus
        self.ad_type = advertising_type
        self.service_uuids = None
        self.manufacturer_data = None
        self.solicit_uuids = None
        self.service_data = None
        self.local_name = None
        self.include_tx_power = None
        self.data = None
        dbus.service.Object.__init__(self, bus, self.path)

    def get_properties(self):
        properties = dict()
        properties['Type'] = self.ad_type
        if self.service_uuids is not None:
            properties['ServiceUUIDs'] = dbus.Array(self.service_uuids,
                                                    signature='s')
        if self.solicit_uuids is not None:
            properties['SolicitUUIDs'] = dbus.Array(self.solicit_uuids,
                                                    signature='s')
        if self.manufacturer_data is not None:
            properties['ManufacturerData'] = dbus.Dictionary(
                self.manufacturer_data, signature='qv')
        if self.service_data is not None:
            properties['ServiceData'] = dbus.Dictionary(self.service_data,
                                                        signature='sv')
        if self.local_name is not None:
            properties['LocalName'] = dbus.String(self.local_name)
        if self.include_tx_power is not None:
            properties['IncludeTxPower'] = dbus.Boolean(self.include_tx_power)

        if self.data is not None:
            properties['Data'] = dbus.Dictionary(
                self.data, signature='yv')
        return {LE_ADVERTISEMENT_IFACE: properties}

    def get_path(self):
        return dbus.ObjectPath(self.path)

    @dbus.service.method(DBUS_PROP_IFACE,
                         in_signature='s',
                         out_signature='a{sv}')
    def GetAll(self, interface):
        if interface != LE_ADVERTISEMENT_IFACE:
            raise InvalidArgsException()
        return self.get_properties()[LE_ADVERTISEMENT_IFACE]

    @dbus.service.method(LE_ADVERTISEMENT_IFACE,
                         in_signature='',
                         out_signature='')
    def Release(self):
        print('%s: Released' % self.path)


class TestAdvertisement(Advertisement):

    def __init__(self, bus, index):
        Advertisement.__init__(self, bus, index, 'peripheral')
        # 只广播 WiFi 配置服务的 UUID
        self.add_service_uuid(WifiService.WIFI_SVC_UUID)
        self.local_name = "around_ble0506"
        self.include_tx_power = False

    def add_service_uuid(self, uuid):
        if not self.service_uuids:
            self.service_uuids = []
        self.service_uuids.append(uuid)

    def add_manufacturer_data(self, manuf_code, data):
        if not self.manufacturer_data:
            self.manufacturer_data = dict()
        self.manufacturer_data[manuf_code] = dbus.Array(data, signature='y')

    def add_service_data(self, uuid, data):
        if not self.service_data:
            self.service_data = dict()
        self.service_data[uuid] = dbus.Array(data, signature='y')
    
    def add_data(self, ad_type, data):
        if not self.data:
            self.data = dict()
        self.data[ad_type] = dbus.Array(data, signature='y')
 
def register_app_cb():
    print('GATT application registered')
 
 
def register_app_error_cb(error):
    print('Failed to register application: ' + str(error))
    mainloop.quit()
 
 
def register_ad_cb():
    print('Advertisement registered')


def register_ad_error_cb(error):
    print('Failed to register advertisement: ' + str(error))
    mainloop.quit()
 
def find_adapter(bus):
    remote_om = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, '/'),
                               DBUS_OM_IFACE)
    objects = remote_om.GetManagedObjects()
 
    for o, props in objects.items():
        if GATT_MANAGER_IFACE in props.keys():
            return o
 
    return None
 
 
def check_dbus_available():
    """检查 D-Bus 是否可用"""
    dbus_paths = ['/var/run/dbus/system_bus_socket', '/run/dbus/system_bus_socket']
    for path in dbus_paths:
        if os.path.exists(path):
            return True
    return False


def main():
    global mainloop

    adapter = None
    print("Searching for Bluetooth Adapter...")
    
    # 先检查 D-Bus 是否可用
    if not check_dbus_available():
        print("错误: D-Bus socket 不可用!")
        print("如果在 Docker 中运行，请确保：")
        print("  1. 主机上 dbus 服务正在运行: sudo systemctl start dbus")
        print("  2. docker-compose.yml 中挂载了 /var/run/dbus")
        return 1
 
    # 默认不重启蓝牙控制器。Realtek WiFi/BT combo 模块在 power off/on 后
    # 容易出现 HCI 乱序包；需要恢复旧行为时设置 BLE_POWER_CYCLE_ON_START=1。
    in_docker = os.path.exists('/.dockerenv')
    try:
        if in_docker:
            os.system('rfkill unblock bluetooth 2>/dev/null')
        else:
            os.system('sudo rfkill unblock bluetooth')

        if env_flag('BLE_POWER_CYCLE_ON_START', False):
            if in_docker:
                os.system('bluetoothctl power off 2>/dev/null')
                time.sleep(1)
                os.system('bluetoothctl power on 2>/dev/null')
            else:
                os.system('sudo bluetoothctl power off')
                time.sleep(1)
                os.system('sudo bluetoothctl power on')
        else:
            print("Bluetooth power cycle skipped (set BLE_POWER_CYCLE_ON_START=1 to enable)")
    except Exception as e:
        print(f"蓝牙初始化警告: {e}")

    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    
    try:
        bus = dbus.SystemBus()
    except dbus.exceptions.DBusException as e:
        print(f"无法连接到 D-Bus: {e}")
        print("请确保 D-Bus 服务正在运行")
        return 1
 
    adapter = find_adapter(bus)
    if not adapter:
        print('GattManager1 interface not found')
        return 1
 
    service_manager = dbus.Interface(
            bus.get_object(BLUEZ_SERVICE_NAME, adapter),
            GATT_MANAGER_IFACE)
    
    ad_manager = dbus.Interface(bus.get_object(BLUEZ_SERVICE_NAME, adapter),
                                LE_ADVERTISING_MANAGER_IFACE)
 
    app = Application(bus)
 
    mainloop = GLib.MainLoop()
 
    print('Registering GATT application...')
 
    service_manager.RegisterApplication(app.get_path(), {},
                                    reply_handler=register_app_cb,
                                    error_handler=register_app_error_cb)

    adv = TestAdvertisement(bus, 0)
    print('Registering advertisement...')
    ad_manager.RegisterAdvertisement(adv.get_path(), {},
                                     reply_handler=register_ad_cb,
                                     error_handler=register_ad_error_cb)
 
    try:
        mainloop.run()
    except KeyboardInterrupt:
        print("BLE server interrupted")
        return 130
    finally:
        try:
            ad_manager.UnregisterAdvertisement(adv.get_path())
            print("Advertisement unregistered")
        except dbus.exceptions.DBusException as e:
            print(f"Advertisement unregister warning: {e}")
        dbus.service.Object.remove_from_connection(adv)

    return 0 if exit_requested else 1

if __name__ == '__main__':
    sys.exit(main())
