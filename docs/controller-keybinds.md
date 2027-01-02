# Controller / HOTAS shortcuts

In **Keybinds**, select the Controller / HOTAS field for Connect to ATC, Edit Mode or Send Location. Hold all desired digital buttons together, then release them all to save. For a single button, press and release it. Escape, switching tabs, a disconnect or the 20-second timeout cancels recording. Hover over a binding for device names and button numbers.

A combination can span a gamepad, stick and throttle. Button order does not matter. The first release fixes the combination. Pressing another button during release cancels recording.

- A shortcut fires once on completion. Release at least one member and press it again to repeat. Releasing alone never triggers an action.
- A and A+B cannot coexist because pressing A would trigger the shorter shortcut first. A+B and A+C can share A. Only an exact match among bound buttons fires. Other held bound buttons block a match. Unbound flight controls are ignored.
- After a disconnect, release and press the controls again. Identical models use connection order to distinguish devices and may swap slots. Check bindings after reconnecting identical devices.
- Only buttons exposed by SDL as joystick buttons are supported. Axes, analog triggers and POV hats are excluded unless the device exposes them as digital buttons. Game input is not suppressed.
- Existing keyboard mappings and single-button records stay in their original format. Combinations use a list of button records. Older versions cannot read combinations. Back up keybinds.json before downgrading.

## Verification

Automated tests cover capture, held inputs, conflicts, device removal, persistence and all three actions. A separate Linux SDL virtual flight stick and virtual gamepad test covered split-device capture, firing, holding and reconnecting. Physical controller and in-game Windows testing remain outstanding.

For physical testing, use a single gamepad button for Edit Mode and two stick/throttle combinations sharing a modifier for ATC and Send Location. Check each order, hold for several seconds, release and repeat. Verify that disconnecting mid-combination cancels it, reconnecting causes no action, and the bindings survive restart. Verify Send Location while seated with Star Citizen focused and ATC off.
