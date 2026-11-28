package com.phonemic.app;

/**
 * 音频发送器抽象：UDP 低延迟优先，TCP 可靠优先。
 *
 * <p>实现必须保证 {@link #send} 不做耗时等待；丢包时宁可丢帧也不能阻塞采集线程。
 */
public interface AudioSender {

    /** 建立连接/套接字。抛出异常表示无法开始发送。 */
    void start() throws Exception;

    /**
     * 发送一帧 PCM。
     *
     * @param pcm      S16LE 裸 PCM
     * @param length   有效字节数
     * @param samples  每声道样本数
     * @param sampleRate 采样率
     * @param channels 声道数
     */
    void send(byte[] pcm, int length, int samples, int sampleRate, int channels);

    /** 关闭并释放资源，可重复调用。 */
    void stop();

    /** 尽力通知对端"我要走了"；不支持则空实现。 */
    default void bye() {
    }

    /** 已发送的音频包数。 */
    long packets();

    /** 已发送的字节数。 */
    long bytes();

    /** 通道名，用于界面显示。 */
    String channelName();

    /** 最近一次错误的描述，无错误返回 null。 */
    String lastError();

    /**
     * 尝试收一个心跳应答（HELLO_ACK），带超时。
     *
     * <p>让心跳复用音频自己的 socket：只有一个通道、一个真相来源，
     * 也不会有"另开一个绑固定端口的 socket"带来的端口冲突与坏死问题。
     *
     * @return 收到应答返回 true
     */
    default boolean pollAck(int timeoutMs) {
        return false;
    }

    /** 发一个 HELLO 心跳；不支持则空实现。 */
    default void sendHello(String json) {
    }
}
