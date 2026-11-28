package com.phonemic.app;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;

/**
 * PhoneMic 传输协议 v1（与 PC 端 pc/phonemic/protocol.py 严格一致）。
 *
 * <p>所有多字节整数均为小端序。详见 docs/PROTOCOL.md。
 */
public final class ControlProtocol {

    public static final byte[] MAGIC_AUDIO = {'P', 'M', 'I', 'C'};
    public static final byte[] MAGIC_TCP = {'P', 'M', 'T', 'C'};
    public static final byte VERSION = 1;

    public static final byte TYPE_PCM = 0x01;
    public static final byte TYPE_HELLO = 0x10;
    public static final byte TYPE_HELLO_ACK = 0x11;
    public static final byte TYPE_BYE = 0x12;

    public static final int HEADER_SIZE = 18;
    public static final int TCP_HEADER_SIZE = 8;

    public static final int DEFAULT_UDP_PORT = 47777;
    public static final int DEFAULT_TCP_PORT = 47778;
    public static final int DEFAULT_DISCOVERY_PORT = 47779;

    private ControlProtocol() {
    }

    /**
     * 构造 18 字节音频包头。
     *
     * @param type        包类型
     * @param seq         包序号（uint16 回绕）
     * @param timestampMs 采集时刻（uint32 回绕）
     * @param sampleRate  采样率
     * @param channels    声道数
     * @param bits        位深
     * @param samples     本包每声道样本数
     */
    public static byte[] audioHeader(byte type, int seq, long timestampMs,
                                     int sampleRate, int channels, int bits, int samples) {
        ByteBuffer b = ByteBuffer.allocate(HEADER_SIZE).order(ByteOrder.LITTLE_ENDIAN);
        b.put(MAGIC_AUDIO);
        b.put(VERSION);
        b.put(type);
        b.putShort((short) (seq & 0xFFFF));
        b.putInt((int) (timestampMs & 0xFFFFFFFFL));
        b.putShort((short) sampleRate);
        b.put((byte) channels);
        b.put((byte) bits);
        b.putShort((short) samples);
        return b.array();
    }

    /** 构造 TCP 帧头（magic + payload 长度）。 */
    public static byte[] tcpHeader(int payloadLength) {
        ByteBuffer b = ByteBuffer.allocate(TCP_HEADER_SIZE).order(ByteOrder.LITTLE_ENDIAN);
        b.put(MAGIC_TCP);
        b.putInt(payloadLength);
        return b.array();
    }

    /** 构造控制包（HELLO / HELLO_ACK / BYE），payload 为 JSON。 */
    public static byte[] control(byte type, String json) {
        byte[] payload = json == null ? new byte[0] : json.getBytes(StandardCharsets.UTF_8);
        // 控制包复用音频包头；samples 字段携带 payload 字节数（每"样本"1 字节）
        byte[] head = audioHeader(type, 0, System.currentTimeMillis(), 0, 1, 8, payload.length);
        byte[] out = new byte[head.length + payload.length];
        System.arraycopy(head, 0, out, 0, head.length);
        System.arraycopy(payload, 0, out, head.length, payload.length);
        return out;
    }

    /** 从收到的控制包里取出 type；非法返回 -1。 */
    public static int peekType(byte[] data, int length) {
        if (length < HEADER_SIZE) {
            return -1;
        }
        for (int i = 0; i < 4; i++) {
            if (data[i] != MAGIC_AUDIO[i]) {
                return -1;
            }
        }
        if (data[4] != VERSION) {
            return -1;
        }
        return data[5] & 0xFF;
    }

    /** 取出控制包 payload 的 UTF-8 字符串。 */
    public static String payloadOf(byte[] data, int length) {
        if (length <= HEADER_SIZE) {
            return "";
        }
        return new String(data, HEADER_SIZE, length - HEADER_SIZE, StandardCharsets.UTF_8);
    }

    /** 极简 JSON 取值（避免引入 json 依赖，够用即可）。 */
    public static String jsonString(String json, String key) {
        if (json == null) {
            return null;
        }
        String pat = "\"" + key + "\"";
        int i = json.indexOf(pat);
        if (i < 0) {
            return null;
        }
        int colon = json.indexOf(':', i + pat.length());
        if (colon < 0) {
            return null;
        }
        int p = colon + 1;
        while (p < json.length() && Character.isWhitespace(json.charAt(p))) {
            p++;
        }
        if (p >= json.length() || json.charAt(p) != '"') {
            return null;
        }
        StringBuilder sb = new StringBuilder();
        for (int q = p + 1; q < json.length(); q++) {
            char c = json.charAt(q);
            if (c == '\\' && q + 1 < json.length()) {
                sb.append(json.charAt(++q));
            } else if (c == '"') {
                return sb.toString();
            } else {
                sb.append(c);
            }
        }
        return null;
    }

    /** 取出 JSON 里的整数（字段缺失返回 def）。 */
    public static int jsonInt(String json, String key, int def) {
        if (json == null) {
            return def;
        }
        String pat = "\"" + key + "\"";
        int i = json.indexOf(pat);
        if (i < 0) {
            return def;
        }
        int colon = json.indexOf(':', i + pat.length());
        if (colon < 0) {
            return def;
        }
        int p = colon + 1;
        while (p < json.length() && Character.isWhitespace(json.charAt(p))) {
            p++;
        }
        int start = p;
        while (p < json.length() && (Character.isDigit(json.charAt(p)) || json.charAt(p) == '-')) {
            p++;
        }
        if (p == start) {
            return def;
        }
        try {
            return Integer.parseInt(json.substring(start, p));
        } catch (NumberFormatException e) {
            return def;
        }
    }

    /** JSON 字符串转义。 */
    public static String escape(String s) {
        if (s == null) {
            return "";
        }
        StringBuilder sb = new StringBuilder(s.length() + 8);
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                default:
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
            }
        }
        return sb.toString();
    }
}
