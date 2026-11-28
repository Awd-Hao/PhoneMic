package com.phonemic.app;

import java.io.IOException;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.InetSocketAddress;

/** UDP 音频发送：10ms 一包，低延迟、容忍丢包。 */
public final class UdpAudioSender implements AudioSender {

    private final String host;
    private final int port;

    private DatagramSocket socket;
    private InetAddress address;
    private int seq;
    private long packets;
    private long bytes;
    private volatile String error;
    private final byte[] buffer = new byte[2048];

    public UdpAudioSender(String host, int port) {
        this.host = host;
        this.port = port;
    }

    @Override
    public void start() throws Exception {
        if (host == null || host.trim().isEmpty()) {
            throw new IllegalArgumentException("没有填写电脑 IP。请填 PC 端界面顶部显示的本机 IP");
        }
        try {
            address = InetAddress.getByName(host.trim());
        } catch (java.net.UnknownHostException e) {
            // 明确区分"地址解析不了"和"连不上"——否则用户只看到"无法建立连接"，无从下手
            throw new java.net.UnknownHostException("无法解析电脑地址「" + host + "」。"
                    + "请填写形如 192.168.20.31 的局域网 IP");
        }
        socket = new DatagramSocket();
        socket.setSendBufferSize(1 << 20);
        try {
            socket.setTrafficClass(0xB8); // DSCP EF：尽量让路由器优先转发
        } catch (Exception ignored) {
            // 部分设备不支持，忽略
        }
        try {
            socket.connect(new InetSocketAddress(address, port));
        } catch (Exception e) {
            throw new java.net.SocketException("无法连接 " + address.getHostAddress() + ":" + port
                    + "（" + e.getClass().getSimpleName() + "）。请确认手机上已连该 WiFi/热点、"
                    + "且电脑端 PhoneMic 已点「开始监听」");
        }
    }

    @Override
    public void send(byte[] pcm, int length, int samples, int sampleRate, int channels) {
        DatagramSocket s = socket;
        if (s == null || s.isClosed()) {
            return;
        }
        byte[] head = ControlProtocol.audioHeader(
                ControlProtocol.TYPE_PCM, seq++, System.currentTimeMillis(),
                sampleRate, channels, 16, samples);
        // 复用缓冲区：先头后载荷，一次发送
        int total = head.length + length;
        if (total > buffer.length) {
            try {
                s.send(new DatagramPacket(head, head.length));
                s.send(new DatagramPacket(pcm, length));
                packets++;
                bytes += total;
            } catch (IOException e) {
                error = e.toString();
            }
            return;
        }
        System.arraycopy(head, 0, buffer, 0, head.length);
        System.arraycopy(pcm, 0, buffer, head.length, length);
        try {
            s.send(new DatagramPacket(buffer, total));
            packets++;
            bytes += total;
        } catch (IOException e) {
            error = e.toString();
        }
    }

    @Override
    public boolean pollAck(int timeoutMs) {
        DatagramSocket s = socket;
        if (s == null || s.isClosed()) {
            return false;
        }
        try {
            s.setSoTimeout(Math.max(1, timeoutMs));
        } catch (Exception e) {
            return false;
        }
        byte[] buf = new byte[2048];
        long deadline = System.currentTimeMillis() + Math.max(1, timeoutMs);
        while (System.currentTimeMillis() <= deadline) {
            java.net.DatagramPacket in = new java.net.DatagramPacket(buf, buf.length);
            try {
                s.receive(in);
            } catch (java.net.SocketTimeoutException e) {
                return false;
            } catch (IOException e) {
                return false;
            }
            if (ControlProtocol.peekType(in.getData(), in.getLength())
                    == ControlProtocol.TYPE_HELLO_ACK) {
                return true;
            }
            // 不是 ACK 就继续等（可能混入其它包）
        }
        return false;
    }

    /** 发一个 HELLO 心跳，让 PC 回 HELLO_ACK。 */
    public void sendHello(String json) {
        DatagramSocket s = socket;
        if (s == null || s.isClosed() || address == null) {
            return;
        }
        try {
            byte[] pkt = ControlProtocol.control(ControlProtocol.TYPE_HELLO, json);
            s.send(new DatagramPacket(pkt, pkt.length, address, port));
        } catch (Exception ignored) {
            // 心跳失败不致命
        }
    }

    @Override
    public void bye() {
        DatagramSocket s = socket;
        if (s == null || s.isClosed() || address == null) {
            return;
        }
        try {
            byte[] pkt = ControlProtocol.control(ControlProtocol.TYPE_BYE, "{}");
            s.send(new DatagramPacket(pkt, pkt.length, address, port));
        } catch (IOException ignored) {
            // 对端可能已经走了，不重要
        }
    }

    @Override
    public void stop() {
        DatagramSocket s = socket;
        socket = null;
        if (s != null) {
            s.close();
        }
    }

    @Override
    public long packets() {
        return packets;
    }

    @Override
    public long bytes() {
        return bytes;
    }

    @Override
    public String channelName() {
        return "UDP";
    }

    @Override
    public String lastError() {
        return error;
    }
}
