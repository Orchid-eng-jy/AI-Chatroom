"""TCP wire format: 4-byte unsigned big-endian byte length + UTF-8 JSON."""
import json
import struct
import uuid

from tcp_trace import frame_lines, message_lines

MAX_FRAME = 1024 * 1024


class ProtocolError(ValueError):
    pass


def request(kind, **data):
    return {"version": 1, "type": kind, "request_id": uuid.uuid4().hex, "data": data}


def validate(obj):
    if not isinstance(obj, dict) or not isinstance(obj.get("type"), str):
        raise ProtocolError("报文必须是带 type 字段的 JSON 对象")
    if obj.get("version", 1) != 1:
        raise ProtocolError("不支持的协议版本")
    if not isinstance(obj.get("payload"), dict):
        raise ProtocolError("payload 必须是对象")
    if not isinstance(obj.get("request_id", ""), str):
        raise ProtocolError("request_id 必须是字符串")
    return obj


def encode(obj):
    validate(obj)
    body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not 0 < len(body) <= MAX_FRAME:
        raise ProtocolError("报文长度超出限制")
    return struct.pack("!I", len(body)) + body


class Decoder:
    def __init__(self, trace=None):
        self.buffer = bytearray()
        self.trace = trace
        self.chunk_count = 0
        self.frame_count = 0

    def feed(self, data):
        before = len(self.buffer)
        self.buffer.extend(data)
        self.chunk_count += 1
        tracing = self.trace is not None and self.trace.enabled
        lines = ([f"本次 recv  : {len(data)} B（应用读取片段，不是 TCP 包）",
                  f"缓冲追加   : {before} B + {len(data)} B = {len(self.buffer)} B"]
                 if tracing else [])
        messages = []
        while len(self.buffer) >= 4:
            length = struct.unpack("!I", self.buffer[:4])[0]
            if not 0 < length <= MAX_FRAME:
                if tracing:
                    self.trace.block("接收失败", lines + [f"非法长度   : {length} B"])
                raise ProtocolError("非法长度前缀")
            if len(self.buffer) < length + 4:
                if tracing:
                    lines.extend(frame_lines(bytes(self.buffer[:4]), length))
                    lines.append(f"等待正文   : 已有 {len(self.buffer)-4}/{length} B，"
                                 f"还缺 {length+4-len(self.buffer)} B；保留半帧")
                break
            header = bytes(self.buffer[:4])
            buffered = len(self.buffer)
            body = bytes(self.buffer[4:4 + length])
            del self.buffer[:4 + length]
            try:
                obj = json.loads(body.decode("utf-8"),
                                 parse_constant=lambda v: (_ for _ in ()).throw(ValueError(v)))
            except (UnicodeError, ValueError, RecursionError) as exc:
                if tracing:
                    self.trace.block("接收失败", lines + ["解析失败   : 非法 UTF-8 JSON"])
                raise ProtocolError("无法解析 UTF-8 JSON 报文") from exc
            messages.append(validate(obj))
            self.frame_count += 1
            if tracing:
                lines.extend([f"提取完整帧 : #{self.frame_count:04d}",
                              *frame_lines(header, length), *message_lines(obj),
                              f"缓冲提取   : {buffered} B -> {len(self.buffer)} B"])
        if tracing:
            if 0 < len(self.buffer) < 4:
                lines.append(f"等待首部   : 已有 {len(self.buffer)}/4 B，"
                             f"还缺 {4-len(self.buffer)} B；保留已有字节")
            lines.append(f"本次结果   : 输出 {len(messages)} 条完整消息 | 剩余缓冲 {len(self.buffer)} B")
            self.trace.block(f"接收 recv #{self.chunk_count:04d}", lines)
        return messages

    def finish(self):
        if self.buffer:
            if self.trace is not None:
                self.trace.block("连接结束 / 半帧未完成", [f"剩余缓冲   : {len(self.buffer)} B，报协议错误"])
            raise ProtocolError("连接结束时存在未完整接收的报文")
