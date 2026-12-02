"""Synthetic idle TMC2209, using pinned Kalico's packed 8N1 UART contract.

Register definitions: klippy/extras/{tmc2208,tmc2209}.py. Reset values and
IOIN version: TMC2209 datasheet rev1.09 sections 6.1 and 6.4. OTP trim and
unwritten tuning registers use synthetic defaults, not a board's OTP image.
"""


def _crc8(data):
    crc = 0
    for byte in data:
        for _ in range(8):
            crc = ((crc << 1) ^ (7 if (crc >> 7) ^ (byte & 1) else 0)) & 255
            byte >>= 1
    return crc


def _pack(data):
    bits = sum(((byte << 1) | 0x200) << (10 * i)
               for i, byte in enumerate(data))
    return bits.to_bytes((10 * len(data) + 7) // 8, 'little')


# Known driver registers only; unimplemented/reserved registers do not respond.
_WRITABLE = {0x00, 0x01, 0x03, 0x04, 0x07, 0x10, 0x11, 0x13, 0x14,
             0x22, 0x40, 0x42, 0x6c, 0x70}
_READABLE = (_WRITABLE - {0x04}) | {
    0x02, 0x05, 0x06, 0x12, 0x41, 0x6a, 0x6b, 0x6f, 0x71, 0x72}
_DEFAULTS = {
    0x00: 0x101,       # GCONF: analog current scale, multistep filter
    0x01: 1,           # GSTAT: power-up reset flag, no driver/charge-pump fault
    0x07: 16,          # FACTORY_CONF: synthetic midrange clock trim, OTTRIM=0
    0x11: 20,          # TPOWERDOWN
    0x6c: 0x10000053,  # CHOPCONF reset value
    0x70: 0xc10d0024,  # PWMCONF reset value
}


class TmcUart:
    def __init__(self):
        self.drivers = {}

    def exchange(self, oid: int, data: bytes, read_len: int) -> bytes:
        if (len(data), read_len) not in ((5, 10), (10, 0)):
            return b''
        count = 4 if read_len else 8
        bits = int.from_bytes(data, 'little')
        raw = bytes((bits >> (10 * i + 1)) & 255 for i in range(count))
        # Repacking checks every start/stop bit (and any padding), not just CRC.
        if (_pack(raw) != data or raw[0] not in (0x05, 0xf5)
                or raw[1] > 3 or _crc8(raw[:-1]) != raw[-1]
                or bool(raw[2] & 0x80) != (not read_len)):
            return b''
        reg = raw[2] & 0x7f
        if reg not in (_READABLE if read_len else _WRITABLE):
            return b''
        key = (oid, raw[1])
        registers = self.drivers.get(key)
        if registers is None:
            registers = dict(_DEFAULTS)
            registers[0x02] = 0
            self.drivers[key] = registers
        if not read_len:
            value = int.from_bytes(raw[3:7], 'big')
            if reg == 0x01:  # GSTAT flags are write-one-to-clear.
                registers[reg] &= ~(value & 7)
            elif reg != 0x04:  # No OTP programming in this synthetic device.
                registers[reg] = value
            registers[0x02] = (registers[0x02] + 1) & 255
            return b''
        value = registers.get(reg, 0)
        # Idle-only model; pin/phase/motion changes need stepper wiring.
        if reg == 0x06:  # IOIN: v0x21, UART high, ENN high, address straps
            value = 0x21000041 | (raw[1] << 2)
        elif reg == 0x12:  # TSTEP: standstill / maximum interval
            value = 0xfffff
        elif reg == 0x6f:  # DRV_STATUS: standstill, hold current, no faults
            hold = registers.get(0x10, 0) & 31
            stealth = not (registers[0x00] & 4)
            value = (1 << 31) | (int(stealth) << 30) | (hold << 16)
        elif reg == 0x72:  # PWM_AUTO: representative learned offsets
            pwm = registers[0x70]
            value = (pwm & 255) | (((pwm >> 8) & 255) << 16)
        reply = bytes([0x05, 0xff, reg]) + value.to_bytes(4, 'big')
        return _pack(reply + bytes([_crc8(reply)]))
