package com.phonemic.app;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Process;
import android.util.Log;

/**
 * 麦克风采集：AudioRecord + 独立线程，按固定帧长（默认 10ms）输出 16bit 单声道 PCM。
 *
 * <p>采集线程优先级设为 URGENT_AUDIO，尽量避免被系统调度打断造成爆音。
 */
public final class AudioCapture {

    private static final String TAG = "PhoneMic.Capture";

    /** 采集回调。 */
    public interface FrameListener {
        void onFrame(byte[] pcm, int length, int samples, int sampleRate, int channels);

        void onError(String message);
    }

    private final int requestedRate;
    private final int source;
    private final int frameMs;
    private final FrameListener listener;

    private AudioRecord record;
    private Thread thread;
    private volatile boolean running;
    private int actualRate;
    private int actualSource;

    public AudioCapture(int requestedRate, int source, int frameMs, FrameListener listener) {
        this.requestedRate = requestedRate;
        this.source = source;
        this.frameMs = frameMs <= 0 ? 10 : frameMs;
        this.listener = listener;
    }

    public int actualSampleRate() {
        return actualRate;
    }

    public int actualSource() {
        return actualSource;
    }

    /** 打开 AudioRecord；失败时自动降级（换音源 / 换采样率）。 */
    @SuppressLint("MissingPermission")
    private boolean open() {
        int[][] sourceCandidates;
        if (source == MediaRecorder.AudioSource.DEFAULT) {
            // 默认策略：优先 VOICE_RECOGNITION，失败再退到 MIC
            sourceCandidates = new int[][]{
                    {MediaRecorder.AudioSource.VOICE_RECOGNITION},
                    {MediaRecorder.AudioSource.MIC},
                    {MediaRecorder.AudioSource.DEFAULT},
            };
        } else {
            sourceCandidates = new int[][]{{source}, {MediaRecorder.AudioSource.MIC}};
        }
        int[] rateCandidates = requestedRate == 48000
                ? new int[]{48000, 44100, 16000}
                : new int[]{requestedRate, 48000, 44100};

        int channelMask = AudioFormat.CHANNEL_IN_MONO;
        int encoding = AudioFormat.ENCODING_PCM_16BIT;

        for (int[] srcGroup : sourceCandidates) {
            int src = srcGroup[0];
            for (int rate : rateCandidates) {
                int minBuf = AudioRecord.getMinBufferSize(rate, channelMask, encoding);
                if (minBuf <= 0) {
                    continue;
                }
                int frameBytes = rate / 1000 * frameMs * 2;
                int bufSize = Math.max(minBuf, frameBytes * 8);
                AudioRecord rec = null;
                try {
                    rec = new AudioRecord(src, rate, channelMask, encoding, bufSize);
                } catch (IllegalArgumentException e) {
                    Log.w(TAG, "AudioRecord 参数被拒绝 rate=" + rate + " src=" + src, e);
                    continue;
                }
                if (rec.getState() == AudioRecord.STATE_INITIALIZED) {
                    record = rec;
                    actualRate = rate;
                    actualSource = src;
                    Log.i(TAG, "AudioRecord 就绪: rate=" + rate + " src=" + src + " buf=" + bufSize);
                    return true;
                }
                rec.release();
            }
        }
        return false;
    }

    /** 是否已经打开成功。 */
    public boolean isReady() {
        return record != null && record.getState() == AudioRecord.STATE_INITIALIZED;
    }

    public void start() {
        if (running) {
            return;
        }
        if (!open()) {
            listener.onError("无法打开麦克风（可能被其它应用占用或权限被拒绝）");
            return;
        }
        running = true;
        thread = new Thread(this::loop, "phonemic-capture");
        thread.start();
    }

    private void loop() {
        Process.setThreadPriority(Process.THREAD_PRIORITY_URGENT_AUDIO);
        AudioRecord rec = record;
        if (rec == null) {
            return;
        }
        int frameSamples = actualRate / 1000 * frameMs;
        int frameBytes = frameSamples * 2;
        int readChunk = frameBytes * 4;
        byte[] chunk = new byte[readChunk];
        byte[] frame = new byte[frameBytes];
        int filled = 0;
        try {
            rec.startRecording();
            if (rec.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                running = false;
                listener.onError("麦克风启动失败（可能被其它应用占用）");
                return;
            }
            while (running) {
                int n = rec.read(chunk, 0, readChunk);
                if (n <= 0) {
                    if (n == AudioRecord.ERROR_INVALID_OPERATION || n == AudioRecord.ERROR_BAD_VALUE) {
                        listener.onError("读取麦克风数据出错：" + n);
                        break;
                    }
                    continue;
                }
                int offset = 0;
                while (offset < n) {
                    int need = frameBytes - filled;
                    int take = Math.min(need, n - offset);
                    System.arraycopy(chunk, offset, frame, filled, take);
                    filled += take;
                    offset += take;
                    if (filled == frameBytes) {
                        listener.onFrame(frame, frameBytes, frameSamples, actualRate, 1);
                        filled = 0;
                    }
                }
            }
        } catch (Throwable t) {
            Log.e(TAG, "采集线程异常", t);
            listener.onError(describe(t));
        } finally {
            try {
                if (rec.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) {
                    rec.stop();
                }
            } catch (IllegalStateException ignored) {
                // 忽略
            }
            try {
                rec.release();
            } catch (Exception ignored) {
                // 忽略
            }
            record = null;
            running = false;
        }
    }

    public void stop() {
        running = false;
        AudioRecord rec = record;
        if (rec != null) {
            try {
                // 让阻塞中的 read() 尽快返回
                rec.stop();
            } catch (IllegalStateException ignored) {
                // 忽略
            }
        }
        Thread t = thread;
        thread = null;
        if (t != null) {
            try {
                t.join(600);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }

    public boolean isRunning() {
        return running;
    }

    /**
     * 把采集线程里的异常翻译成能定位问题的文字。
     *
     * <p>这里曾经把所有异常都写成"采集线程异常：<对象>"，把真实原因盖住了。
     * 实际踩过的坑：下游（MicService）从采集线程直接更新界面控件，抛
     * {@code CalledFromWrongThreadException}，被这一层 catch(Throwable) 吞成一句话，
     * 看起来像麦克风坏了。所以现在把类型和消息都带出来。
     */
    private static String describe(Throwable t) {
        String name = t.getClass().getSimpleName();
        String msg = t.getMessage() == null ? "" : t.getMessage();
        if (name.contains("CalledFromWrongThread")) {
            return "内部错误：有代码从后台线程更新了界面（" + name + "）。"
                    + "这是程序缺陷，不是麦克风问题，请把这一行反馈给我";
        }
        if (t instanceof IllegalStateException) {
            return "麦克风状态异常（" + msg + "）。可能被其它应用抢占，请重试";
        }
        return "采集线程异常：" + name + (msg.isEmpty() ? "" : " " + msg);
    }
}
