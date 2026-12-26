"""Scribe local-doubao-asr wire codec. Transport is handled by websockets."""

import json

HOST = "frontier-audio-ime-ws.doubao.com"


def varint(n):
    out = bytearray()
    while n > 127:
        out.append((n & 127) | 128)
        n >>= 7
    out.append(n)
    return bytes(out)


def field(n, value):
    if isinstance(value, int):
        return varint(n << 3) + varint(value)
    if isinstance(value, str):
        value = value.encode()
    return varint((n << 3) | 2) + varint(len(value)) + value


def parse(data):
    i = 0
    out = {}

    def readvar():
        nonlocal i
        n = shift = 0
        while True:
            z = data[i]
            i += 1
            n |= (z & 127) << shift
            if not z & 128:
                return n
            shift += 7
            if shift > 63:
                raise ValueError("invalid varint")

    while i < len(data):
        tag = readvar()
        wire = tag & 7
        number = tag >> 3
        if wire == 0:
            value = readvar()
        elif wire == 2:
            n = readvar()
            value = data[i : i + n]
            i += n
        else:
            raise ValueError("unsupported protobuf wire")
        out[number] = value
    return out


def request(method, token, rid, payload=None, audio=None, state=None):
    result = field(2, token) + field(3, "ASR") + field(5, method) + field(8, rid)
    if payload is not None:
        result += field(6, json.dumps(payload))
    if audio is not None:
        result += field(7, audio)
    if state is not None:
        result += field(9, state)
    return result
