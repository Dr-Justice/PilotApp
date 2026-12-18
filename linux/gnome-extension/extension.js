import { Extension } from 'resource:///org/gnome/shell/extensions/extension.js';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Clutter from 'gi://Clutter';

const DBUS_XML = `
<node>
  <interface name="org.gnome.shell.extensions.FocusedWindow">
    <method name="Get">
      <arg type="s" direction="out" name="window" />
    </method>
    <method name="SendKey">
      <arg type="u" direction="in" name="expectedPid" />
      <arg type="s" direction="in" name="keyName" />
      <arg type="b" direction="out" name="sent" />
    </method>
    <signal name="FocusChanged">
      <arg type="s" name="window" />
    </signal>
  </interface>
</node>`;

export default class RRPilotFocusExtension extends Extension {
  _focusInfo() {
    const win = global.display.focus_window;
    if (!win || !win.has_focus())
      return '{}';
    const pid = win.get_pid();
    if (!Number.isInteger(pid) || pid <= 0)
      return '{}';
    return JSON.stringify({ pid, focus: true });
  }

  Get() {
    return this._focusInfo();
  }

  SendKey(expectedPid, keyName) {
    // Focus validation and key injection run synchronously on Mutter's main
    // loop. The app cannot race a separate global-input process between them.
    const win = global.display.focus_window;
    if (!win || !win.has_focus() || win.get_pid() !== expectedPid)
      return false;

    const keyMap = {
      'Return': [Clutter.KEY_Return],
      'F12': [Clutter.KEY_F12],
      'ctrl+v': [Clutter.KEY_Control_L, Clutter.KEY_v],
    };
    const sequence = keyMap[keyName];
    if (!sequence)
      return false;

    const keyboard = this._keyboard;
    if (!keyboard)
      return false;

    let eventTime = GLib.get_monotonic_time();
    if (keyName === 'ctrl+v') {
      keyboard.notify_keyval(eventTime, sequence[0], Clutter.KeyState.PRESSED);
      eventTime += 1000;
      keyboard.notify_keyval(eventTime, sequence[1], Clutter.KeyState.PRESSED);
      eventTime += 1000;
      keyboard.notify_keyval(eventTime, sequence[1], Clutter.KeyState.RELEASED);
      eventTime += 1000;
      keyboard.notify_keyval(eventTime, sequence[0], Clutter.KeyState.RELEASED);
    } else {
      keyboard.notify_keyval(eventTime, sequence[0], Clutter.KeyState.PRESSED);
      eventTime += 1000;
      keyboard.notify_keyval(eventTime, sequence[0], Clutter.KeyState.RELEASED);
    }
    return true;
  }

  enable() {
    this._keyboard = Clutter.get_default_backend().get_default_seat()
      .create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    this._dbus = Gio.DBusExportedObject.wrapJSObject(DBUS_XML, this);
    this._dbus.export(Gio.DBus.session,
      '/org/gnome/shell/extensions/FocusedWindow');
    this._focusSignal = global.display.connect('notify::focus-window', () => {
      this._dbus.emit_signal('FocusChanged', new GLib.Variant('(s)', [this._focusInfo()]));
    });
  }

  disable() {
    if (this._focusSignal !== undefined) {
      global.display.disconnect(this._focusSignal);
      this._focusSignal = undefined;
    }
    if (this._dbus) {
      this._dbus.flush();
      this._dbus.unexport();
      this._dbus = null;
    }
    this._keyboard = null;
  }
}
