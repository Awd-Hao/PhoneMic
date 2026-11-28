package com.phonemic.app;

import java.io.BufferedOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * TCP 音频发送：不丢包，适合 WiFi 干扰大、UDP 丢包严重的环境。
 *
 * <p>连接后先发一个 18 字节 UDP 格式包头声明参数，之后持续发 TC 帧。
 * 写失败（对端关闭/网络断开）时置错误标记，由上层决定是否重连。
 */
public final class TcpAudioSender implements AudioSender {

    private final String host;
    private final int port;
    private final int sampleRate;
    private final int channels;

    private Socket socket;
    private OutputStream out;
    private int seq;
    private long packets;
    private long bytes;
    private volatile String error;
    private boolean declared;

    public TcpAudioSender(String host, int port, int sampleRate, int channels) {
        this.host = host;
        this.port = port;
        this.sampleRate = sampleRate;
        this.channels = channels;
    }

    @Override
    public void start() throws Exception {
        if (host == null || host.trim().isEmpty()) {
            throw new IllegalArgumentException("没有填写电脑 IP。请填 PC 端界面顶部显示的本机 IP");
        }
        java.net.InetAddress addr;
        try {
            addr = java.net.InetAddress.getByName(host.trim());
        } catch (java.net.UnknownHostException e) {
            throw new java.net.UnknownHostException("无法解析电脑地址「" + host + "」。"
                    + "请填写形如 192.168.20.31 的局域网 IP");
        }
        Socket s = new Socket();
        s.setTcpNoDelay(true);
        s.setSendBufferSize(1 << 20);
        try {
            s.connect(new InetSocketAddress(addr, port), 5000);
        } catch (IOException e) {
            throw new IOException("连不上 " + addr.getHostAddress() + ":" + port
                    + "（" + e.getClass().getSimpleName()
                    + "）。TCP 模式要求电脑端 PhoneMic 正在监听，且防火墙放行该端口");
        }
        socket = s;
        out = new BufferedOutputStream(s.getOutputStream(), 1 << 16);
        try {
            socket.setSoTimeout(0);
            socket.setKeepAlive(true);
        } catch (IOException ignored) {
            // 忽略
        }
        // 声明音频参数（PC 端按 18 字节头解析一次）
        out.write(ControlProtocol.audioHeader(ControlProtocol.TYPE_PCM, 0, 0,
                sampleRate, channels, 16, 0));
        out.flush();
        declared = true;
        seq = 0;
    }

    @Override
    public void send(byte[] pcm, int length, int samples, int sampleRate, int channels) {
        OutputStream o = out;
        if (o == null || !declared) {
            return;
        }
        try {
            o.write(ControlProtocol.tcpHeader(length));
            o.write(pcm, 0, length);
            // 攒够一定量再 flush，兼顾延迟与吞吐（每 4 帧 ≈ 40ms 强制刷出）
            if ((packets & 0x3) == 0) {
                o.flush();
            }
            packets++;
            bytes += length + ControlProtocol.TCP_HEADER_SIZE;
        } catch (IOException e) {
            error = e.toString();
            stop();
        }
    }

    @Override
    public void stop() {
        OutputStream o = out;
        out = null;
        declared = false;
        if (o != null) {
            try {
                o.flush();
            } catch (IOException ignored) {
                // 忽略
            }
        }
        Socket s = socket;
        socket = null;
        if (s != null) {
            try {
                s.close();
            } catch (IOException ignored) {
                // 忽略
            }
        }
    }

    @Override
    public boolean pollAck(int timeoutMs) {
        // TCP 自带连接状态：写失败会在 send() 里立刻暴露并触发重连，
        // 所以这里只要连接还在就算"在线"，不必依赖 HELLO_ACK 心跳。
        Socket s = socket;
        return s != null && s.isConnected() && !s.isClosed() && error == null;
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
        return "TCP";
    }

    @Override
    public String lastError() {
        return error;
    }
}
