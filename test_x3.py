import unittest

import bluevoice
import keys
import profiles
import x3

BASE = x3._finish(bytearray([4, 0x38, 1] + [0] * 21 + [1] + [7] * 24 + [1] + [0] * 6))


class X3(unittest.TestCase):
    def test_polling(self):
        self.assertEqual(x3.polling_packet(1000).hex(), "06090101fe00000000")
        self.assertEqual(x3.polling_packet(125).hex(), "06090108f700000000")

    def test_dpi_roundtrip(self):
        dpis = [50, 800, 1600, 12800, 12850, 26000]
        p = x3.with_dpi(BASE, dpis, 5)
        self.assertEqual(len(p), 56)
        self.assertEqual(x3.read_dpi(p), (dpis, 5))
        self.assertEqual(p[50] << 8 | p[51], sum(p[3:50]))
        self.assertEqual(p[25:50], BASE[25:50])

    def test_rejects(self):
        for bad in (0, 825, 26050):
            with self.assertRaises(ValueError):
                x3.with_dpi(BASE, [bad] + [800] * 5, 0)

    def test_events(self):
        self.assertEqual(x3.parse_event(bytes.fromhex("0310400104")), ("battery", 40))
        self.assertEqual(x3.parse_event(bytes.fromhex("0310400000")), ("offline", None))
        self.assertEqual(x3.parse_event(bytes.fromhex("0300100300")), ("stage", 2))
        self.assertEqual(x3.parse_event(bytes.fromhex("0310500009")), ("ack", (9, True)))
        self.assertIsNone(x3.parse_event(b"\x03"))

    def test_macro(self):
        ev = [(0x37, True, 10), (0x37, False, 10), (0x1E, True, 1500), (0x1E, False, 10)]
        p = x3.macro_packet(7, ev, 2, 5)
        self.assertEqual(len(p), 131)
        self.assertEqual(p[:8].hex(), "0983080200000005")
        # 1500 ms = 7 x 200 + 100 (byte 11: el bit 0 va siempre puesto)
        self.assertEqual(p[28:39].hex(), "05" "0137" "8137" "0b1e" "0703" "811e")
        self.assertEqual(p[129] << 8 | p[130], sum(p[3:129]))
        c = x3.macro_chunks(p)
        self.assertEqual([(len(x), x[:4].hex()) for x in c], [(64, "09400800"), (64, "09400801"), (64, "090c0802")])
        self.assertEqual(b"".join(x[4:] for x in c)[:128], p[3:])

    def test_macro_rejects(self):
        for bad in ([], [(4, True, 10)], [(4, False, 10)], [(4, True, 10), (4, False, 10)] * 24):
            with self.assertRaises(ValueError):
                x3.macro_packet(7, bad)
        with self.assertRaises(ValueError):
            x3.macro_packet(0, [(4, True, 10), (4, False, 10)])

    def test_delay_idempotent(self):
        for ms in range(0, 5000, 7):
            self.assertEqual(x3.real_delay(x3.real_delay(ms)), x3.real_delay(ms))

    def test_keys(self):
        class E:
            state = 0
        for vk, sym, hid in ((0x41, "a", 4), (0x5A, "z", 0x1D), (0x31, "1", 0x1E), (0x30, "0", 0x27),
                             (0x25, "Left", 0x50), (0x20, "space", 0x2C), (0x10, "Shift_L", 0xE1),
                             (0x70, "F1", 0x3A), (0x7B, "F12", 0x45), (0x61, "1", 0x59), (0x0D, "Return", 0x28)):
            E.keycode, E.keysym = vk, sym
            self.assertEqual(keys.from_event(E), hid, sym)

    def test_bluevoice_card(self):
        eq = {b: {"frequency": 1, "gain": g, "width": 1} for b, g in zip(bluevoice.BANDS, (4.4889164, 1.0854255, 3.80821824))}
        card = {"blueVoiceSettings": {"settings": {"volume": 1, "voiceEq": {"enabled": True, **eq}, "compressor": {"ratio": 3}}}}
        now = {"gains": [13.0, 0.7, 11.6]}
        self.assertEqual(bluevoice._with_values(card, now, 100, True, [13.0, 0.7, 11.6]), card)
        s = bluevoice._with_values(card, now, 80, False, [13.0, -15, 11.6])["blueVoiceSettings"]["settings"]
        self.assertEqual((s["volume"], s["voiceEq"]["enabled"], s["compressor"]), (0.8, False, {"ratio": 3}))
        self.assertEqual(s["voiceEq"]["low"]["gain"], 4.4889164)
        self.assertEqual(bluevoice.to_db(s["voiceEq"]["mid"]["gain"]), -15)
        with self.assertRaises(ValueError):
            bluevoice._with_values(card, now, 100, True, [16, 0, 0])

    def test_profiles(self):
        pkt, ev = BASE.hex(), [[4, True, 10], [4, False, 10]]
        old = {"mouse": {"packet": pkt, "hz": 500}, "macros": {"library": {"M": ev}, "buttons": "02" * 54,
               "assign": {"7": ["M", 0, 1]}}, "macros_applied": {"7": ["M", 0, 1, ev]}}
        s = profiles.load(old)
        g = s["profiles"]["General"]
        self.assertEqual((g["mouse"]["hz"], g["assign"], s["device"]["packet"]), (500, {"7": ["M", 0, 1]}, pkt))
        self.assertEqual(s["device"]["macros"], old["macros_applied"])
        self.assertEqual(profiles.load(s), s)
        s["profiles"]["Juego"] = profiles.new_profile(g)
        s["profiles"]["Juego"]["exes"].append("j.exe")
        profiles.rename_macro(s, "M", "N")
        self.assertEqual([p["assign"]["7"][0] for p in s["profiles"].values()], ["N", "N"])
        profiles.delete_macro(s, "N")
        self.assertEqual([p["assign"] for p in s["profiles"].values()], [{}, {}])
        self.assertEqual(profiles.exe_map(s), {"j.exe": "Juego"})
        self.assertEqual(profiles.load({})["active"], "General")

    def test_pick(self):
        m = {"a.exe": "A", "b.exe": "B"}
        self.assertEqual(profiles.pick(m, {"x.exe"}, "x.exe", "A"), "General")
        self.assertEqual(profiles.pick(m, {"a.exe", "b.exe"}, "b.exe", "A"), "B")
        self.assertEqual(profiles.pick(m, {"a.exe", "b.exe"}, "x.exe", "B"), "B")
        self.assertEqual(profiles.pick(m, {"a.exe"}, "x.exe", "General"), "A")

    def test_buttons(self):
        base = bytes([2, 0, 0] * 18)
        p = x3.buttons_packet(base, {7})
        self.assertEqual((len(p), p[:3].hex(), p[24:27].hex()), (59, "083b01", "120008"))
        self.assertEqual(p[57] << 8 | p[58], sum(p[3:57]))
        self.assertEqual(x3.buttons_packet(p[3:57], set())[24:27].hex(), "050000")


if __name__ == "__main__":
    unittest.main()
