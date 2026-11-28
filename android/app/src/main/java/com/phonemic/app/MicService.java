package com.phonemic.app;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.util.Log;

import java.util.Locale;
import java.util.concurrent.atomic.AtomicLong;

import androidx.core.app.NotificationCompat;

/**
 * 前台服务：息屏后继续把麦克风数据推给 PC。
 *
 * <p>同时负责重发 HELLO 心跳，让 PC 端知道手机在线（UDP 无连接，必须周期性告知）。
 */
public class MicService extends Service implements AudioCapture.FrameListener {

    private static final String TAG = "PhoneMic.Service";

    public static final String ACTION_START = "com.phonemic.app.START";
    public static final String ACTION_STOP = "com.phonemic.app.STOP";

    public static final String EXTRA_HOST = "host";
    public static final String EXTRA_PORT = "port";
    public static final String EXTRA_AUTH = "auth";
    public static final String EXTRA_RATE = "rate";
    public static final String EXTRA_SOURCE = "source";
    public static final String EXTRA_TRANSPORT = "transport";

    private static final String CHANNEL_ID = "phonemic_stream";
    private static final int NOTIFICATION_ID = 0x50C1;

    /** 界面回调（弱引用，避免泄漏）。 */
    public interface Listener {
        void onStatus(String status, long packets, long bytes, String channel, String error);

        void onStateChanged(boolean running);
    }

    private static volatile MicService instance;
    private static Listener listener;

    private AudioCapture capture;
    private AudioSender sender;
    private android.net.wifi.WifiManager.WifiLock wifiLock;
    private PowerManager.WakeLock wakeLock;

    private volatile boolean running;
    private String host;
    private int port;
    private String auth = "";
    private int rate = 48000;
    private int source = 0;
    private String transport = "udp";

    private long startTime;
    private int lastPacketCount;
    private long lastPacketTime;
    private final AtomicLong sentPackets = new AtomicLong();
    private Thread helloThread;
    private volatile boolean helloRunning;

    /**
     * 交互线程句柄（只在主线程改，采集线程只读）。
     *
     * <p>这里**没有断线重连状态**。曾经做过基于心跳应答的自动在线检测 + 自动重连，
     * 结果每一轮调整都引入新问题（585 包误判、3000 包误判、跨线程碰界面崩溃），
     * 而收益只是"不用手动重启一次"。结论是：这个功能的复杂度远超它的价值。
     * 现在链路断了就由用户点一次「停止发送」→「开始发送」，行为可预期、不会自伤。
     */
    private final android.os.Handler ui = new android.os.Handler(android.os.Looper.getMainLooper());

    /** 最近一次启动/运行错误；界面据此显示"为什么没在发送"。 */
    private volatile String lastError = "";

    /** 启动代次：用于丢弃过期的异步回调（用户中途点了停止时）。 */
    private int beginToken;
    private volatile boolean stopping;

    public static MicService get() {
        return instance;
    }

    public static void setListener(Listener l) {
        listener = l;
    }

    public static boolean isRunningNow() {
        MicService s = instance;
        return s != null && s.running;
    }

    /** 最近一次启动失败的原因（空串表示没有错误）。 */
    public static String lastError() {
        MicService s = instance;
        return s == null ? "" : s.lastError;
    }

    /** 清掉上次的错误记录（用户重试时调用，避免界面一直显示旧错误）。 */
    public static void clearError() {
        MicService s = instance;
        if (s != null) {
            s.lastError = "";
        }
    }

    /** 启动采集与发送（从界面调用）。 */
    public static void start(Context ctx, String host, int port, String auth,
                             int rate, int source, String transport) {
        Intent i = new Intent(ctx, MicService.class);
        i.setAction(ACTION_START);
        i.putExtra(EXTRA_HOST, host);
        i.putExtra(EXTRA_PORT, port);
        i.putExtra(EXTRA_AUTH, auth);
        i.putExtra(EXTRA_RATE, rate);
        i.putExtra(EXTRA_SOURCE, source);
        i.putExtra(EXTRA_TRANSPORT, transport);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            ctx.startForegroundService(i);
        } else {
            ctx.startService(i);
        }
    }

    public static void stop(Context ctx) {
        Intent i = new Intent(ctx, MicService.class);
        i.setAction(ACTION_STOP);
        ctx.startService(i);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        createChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : null;
        if (ACTION_STOP.equals(action)) {
            shutdown("已停止");
            stopSelf();
            return START_NOT_STICKY;
        }
        if (ACTION_START.equals(action) && intent != null) {
            if (running) {
                shutdown("重新开始");
            }
            host = intent.getStringExtra(EXTRA_HOST);
            port = intent.getIntExtra(EXTRA_PORT, ControlProtocol.DEFAULT_UDP_PORT);
            auth = intent.getStringExtra(EXTRA_AUTH);
            if (auth == null) {
                auth = "";
            }
            rate = intent.getIntExtra(EXTRA_RATE, 48000);
            source = intent.getIntExtra(EXTRA_SOURCE, 0);
            transport = intent.getStringExtra(EXTRA_TRANSPORT);
            if (transport == null) {
                transport = "udp";
            }
            begin();
        }
        return START_NOT_STICKY;
    }

    // ------------------------------------------------------------ 启动/停止
    /**
     * 启动发送。
     *
     * <p>**必须在后台线程里做网络初始化。** Android 禁止在主线程做网络操作，
     * 否则 {@code DatagramSocket.connect()} / {@code InetAddress.getByName()}
     * 会抛 {@code NetworkOnMainThreadException}。
     * 之前这里的调用链是 onStartCommand → begin() → 直接建 socket（主线程），
     * 于是**每次启动都必然失败**，而且异常被包装成"无法连接…"这种误导性文案。
     *
     * <p>拆成两段：
     * <ol>
     *   <li>主线程：立刻 startForeground（系统要求 5 秒内），并开麦克风；</li>
     *   <li>后台线程：建网络连接、启动心跳，完成后回到主线程更新状态。</li>
     * </ol>
     */
    private void begin() {
        startTime = System.currentTimeMillis();
        lastPacketCount = 0;
        lastPacketTime = System.currentTimeMillis();
        sentPackets.set(0);
        stopping = false;      // 新一轮启动，允许异步回调生效

        // 前台服务必须先声明，否则系统会在几秒内把它杀掉（表现为"一按就退出"）。
        try {
            startForeground(NOTIFICATION_ID, buildNotification("正在连接 " + host + ":" + port));
        } catch (Exception e) {
            Log.e(TAG, "startForeground 失败", e);
            running = false;
            failStart("无法进入前台服务（" + e.getClass().getSimpleName()
                    + "）。请检查应用通知权限是否被关闭");
            return;
        }
        acquireLocks();

        // 麦克风可以留在主线程：AudioRecord 构造是本地调用，不涉及网络
        capture = new AudioCapture(rate, source, 10, this);
        capture.start();
        if (!capture.isReady() && !capture.isRunning()) {
            failStart("无法打开麦克风。可能被其它应用占用，或收集来源不被本机支持，"
                    + "请到「采集来源」换一个再试");
            return;
        }

        // 网络部分交给后台线程
        final int startToken = ++beginToken;
        new Thread(() -> {
            AudioSender fresh = null;
            try {
                fresh = "tcp".equals(transport)
                        ? new TcpAudioSender(host, port, rate, 1)
                        : new UdpAudioSender(host, port);
                fresh.start();
            } catch (Exception e) {
                Log.e(TAG, "建立连接失败", e);
                final String detail = describeConnectError(e);
                ui.post(() -> failStart("无法建立连接：" + detail));
                if (fresh != null) {
                    fresh.stop();
                }
                return;
            }
            final AudioSender ready = fresh;
            ui.post(() -> {
                // 期间用户可能已经点了停止、或又发起了一次启动：
                // 用 token 判断这次回调是否还有效，避免把已停止的服务重新标记为运行中
                if (startToken != beginToken || stopping) {
                    ready.stop();
                    return;
                }
                sender = ready;
                if ("udp".equals(transport)) {
                    startHelloLoop();
                }
                running = true;
                lastError = "";
                if (listener != null) {
                    listener.onStateChanged(true);
                }
                notify(String.format(Locale.US, "发送中 → %s:%d（%s）",
                        host, port, ready.channelName()), false);
            });
        }, "phonemic-connect").start();
    }

    /** 把连接异常翻译成用户能照着做的说明。 */
    private String describeConnectError(Exception e) {
        String cls = e.getClass().getSimpleName();
        String msg = e.getMessage() == null ? "" : e.getMessage();
        if (e instanceof java.net.UnknownHostException || msg.contains("无法解析")) {
            return "地址有问题：" + msg;
        }
        if (e instanceof java.net.SocketTimeoutException) {
            return "连接超时，电脑没响应。请确认电脑上 PhoneMic 已点「开始监听」";
        }
        return cls + " " + msg;
    }

    /**
     * 启动失败：**不停止服务**，而是把原因留在界面上。
     *
     * <p>早期版本这里是 {@code stopSelf()}，服务一自杀界面就整个消失，用户只看到
     * "点了开始发送，App 自动退出"，完全不知道原因，也没法重试。
     */
    private void failStart(String message) {
        running = false;
        helloRunning = false;
        AudioCapture c = capture;
        capture = null;
        if (c != null) {
            c.stop();
        }
        AudioSender s = sender;
        sender = null;
        if (s != null) {
            s.stop();
        }
        releaseLocks();
        lastError = message;
        Log.e(TAG, "启动失败：" + message);
        notify(message, true);
        // 通知栏保留一条说明，方便息屏后也能看到问题
        try {
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                nm.notify(NOTIFICATION_ID, buildNotification("启动失败：" + message));
            }
        } catch (Exception ignored) {
            // 忽略
        }
        if (listener != null) {
            listener.onStateChanged(false);
        }
    }

    private void shutdown(String reason) {
        boolean wasRunning = running;
        running = false;
        stopping = true;
        beginToken++;          // 让正在进行的异步连接回调失效
        helloRunning = false;
        try {
            ui.removeCallbacksAndMessages(null);   // 取消排队的异步任务
        } catch (Exception ignored) {
            // 忽略
        }
        Thread ht = helloThread;
        helloThread = null;
        if (ht != null) {
            ht.interrupt();
        }
        AudioCapture c = capture;
        capture = null;
        if (c != null) {
            c.stop();
        }
        AudioSender s = sender;
        sender = null;
        if (s != null) {
            s.bye();
            s.stop();
        }
        releaseLocks();
        if (wasRunning) {
            notify(reason, false);
        }
        if (listener != null) {
            listener.onStateChanged(false);
        }
        try {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } catch (Exception ignored) {
            // 忽略
        }
    }

    private void acquireLocks() {
        try {
            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null) {
                wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "phonemic:stream");
                wakeLock.setReferenceCounted(false);
                wakeLock.acquire(6 * 60 * 60 * 1000L);
            }
            android.net.wifi.WifiManager wm =
                    (android.net.wifi.WifiManager) getApplicationContext()
                            .getSystemService(Context.WIFI_SERVICE);
            if (wm != null) {
                wifiLock = wm.createWifiLock(android.net.wifi.WifiManager.WIFI_MODE_FULL_HIGH_PERF, "phonemic:wifi");
                wifiLock.setReferenceCounted(false);
                wifiLock.acquire();
            }
        } catch (Exception e) {
            Log.w(TAG, "获取唤醒锁失败（不影响使用）", e);
        }
    }

    private void releaseLocks() {
        try {
            if (wakeLock != null && wakeLock.isHeld()) {
                wakeLock.release();
            }
        } catch (Exception ignored) {
            // 忽略
        }
        wakeLock = null;
        try {
            if (wifiLock != null && wifiLock.isHeld()) {
                wifiLock.release();
            }
        } catch (Exception ignored) {
            // 忽略
        }
        wifiLock = null;
    }

    // --------------------------------------------------------------- 心跳
    /**
     * 心跳：**只发不收，不做任何在线判定**。
     *
     * <p>作用只有一个——让 PC 端知道手机还在（PC 界面靠 HELLO 显示手机设备名）。
     *
     * <p>这里刻意**不做**断线检测与自动重连。曾经实现过基于心跳应答的在线检测，
     * 结果是每一轮调整都引入新问题（585 包误判 → 3000 包误判 → 跨线程碰界面崩溃），
     * 而收益仅仅是省掉一次手动重启。链路真断了就点「停止发送」再「开始发送」，
     * 行为可预期，也不会自己把自己搞坏。
     */
    private void startHelloLoop() {
        helloRunning = true;
        helloThread = new Thread(() -> {
            try {
                while (helloRunning) {
                    AudioSender s = sender;
                    if (s != null) {
                        s.sendHello(helloJson());
                    }
                    // 每 2 秒一次足够让 PC 维持"手机在线"的显示
                    Thread.sleep(2000);
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } catch (Exception e) {
                Log.w(TAG, "心跳线程结束", e);
            }
        }, "phonemic-hello");
        helloThread.start();
    }

    /**
     * 状态文字。
     *
     * <p>不做自动检测之后，界面就得把"到底在不在发"讲清楚，让用户自己判断：
     * 包数在涨 = 链路通；包数长时间不动 = 该点「停止发送」再「开始发送」了。
     */
    private String statusText() {
        AudioSender s = sender;
        if (s == null) {
            return String.format(Locale.US, "已停止（→ %s:%d）", host, port);
        }
        long secs = Math.max(1, (System.currentTimeMillis() - startTime) / 1000);
        return String.format(Locale.US, "%s → %s:%d  已发 %d 包 / %d 秒",
                s.channelName(), host, port, s.packets(), secs);
    }

    // ------------------------------------------------------ AudioCapture 回调
    @Override
    public void onFrame(byte[] pcm, int length, int samples, int sampleRate, int channels) {
        AudioSender s = sender;
        if (!running) {
            return;
        }
        if (s == null) {
            // 发送器还没就绪（刚启动的瞬间），这一帧直接丢，不做任何"重连"动作
            return;
        }
        s.send(pcm, length, samples, sampleRate, channels);
        sentPackets.incrementAndGet();
        long now = System.currentTimeMillis();
        if (now - lastPacketTime >= 400) {
            lastPacketTime = now;
            reportStatus(s.lastError());
            final AudioSender ss = s;
            // 通知栏更新也放到主线程，避免任何跨线程碰 UI 的机会
            ui.post(() -> updateNotification(ss));
        }
    }

    /**
     * 上报状态。
     *
     * <p>**必须在主线程碰界面控件。** 这个方法的调用方来自采集线程，
     * 直接回调 listener 会抛
     * {@code CalledFromWrongThreadException: Only the original thread that created a view hierarchy}，
     * 而且它在采集线程里被 catch(Throwable) 包成"采集线程异常"，把真实原因盖住了。
     * 所以这里统一切回主线程，调用方不必各自记得 post。
     */
    private void reportStatus(String error) {
        final String err = error;
        ui.post(() -> {
            if (listener == null) {
                return;
            }
            AudioSender s = sender;
            listener.onStatus(statusText(), sentPackets.get(), s == null ? 0 : s.bytes(),
                    s == null ? "-" : s.channelName(), err);
        });
    }

    /**
     * 断线重连。只允许一个重连线程，指数退避（0.5s → 1 → 2 → 4s，最多 5 次）。
     * 用尽次数后给出提示，但不停止采集，方便用户看到问题。
     */
    private String helloJson() {
        return "{\"device\":\"" + ControlProtocol.escape(Build.MODEL)
                + "\",\"app\":\"PhoneMic 1.0\",\"sample_rate\":" + rate
                + ",\"frame_ms\":10,\"channel\":\"" + transport + "\",\"auth\":\""
                + ControlProtocol.escape(auth) + "\"}";
    }

    @Override
    public void onError(String message) {
        Log.e(TAG, message);
        // onError 来自采集线程，notify 内部会切回主线程
        notify(message, true);
    }

    /**
     * 上报一条消息。**内部统一切回主线程**，任何线程调用都安全。
     *
     * <p>onError 是从采集线程调进来的，直接碰控件会抛
     * {@code CalledFromWrongThreadException}。
     */
    private void notify(String msg, boolean error) {
        final String text = msg;
        final boolean isError = error;
        ui.post(() -> {
            if (listener == null) {
                return;
            }
            AudioSender s = sender;
            listener.onStatus(text, sentPackets.get(), s == null ? 0 : s.bytes(),
                    s == null ? "-" : s.channelName(),
                    isError ? text : (s == null ? null : s.lastError()));
        });
    }

    // ------------------------------------------------------------- 通知栏
    private void createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
                NotificationChannel ch = new NotificationChannel(CHANNEL_ID,
                        getString(R.string.notif_channel), NotificationManager.IMPORTANCE_LOW);
                ch.setDescription(getString(R.string.notif_channel_desc));
                ch.setShowBadge(false);
                nm.createNotificationChannel(ch);
            }
        }
    }

    private Notification buildNotification(String text) {
        Intent open = new Intent(this, MainActivity.class);
        int piFlags = Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                ? PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE
                : PendingIntent.FLAG_UPDATE_CURRENT;
        PendingIntent content = PendingIntent.getActivity(this, 0, open, piFlags);

        Intent stopIntent = new Intent(this, MicService.class);
        stopIntent.setAction(ACTION_STOP);
        PendingIntent stopPi = PendingIntent.getService(this, 1, stopIntent, piFlags);

        NotificationCompat.Builder b = new NotificationCompat.Builder(this, CHANNEL_ID)
                .setContentTitle(getString(R.string.notif_title))
                .setContentText(text)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(content)
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .addAction(0, getString(R.string.notif_stop), stopPi);
        return b.build();
    }

    private void updateNotification(AudioSender s) {
        if (!running || s == null) {
            return;
        }
        long secs = Math.max(1, (System.currentTimeMillis() - startTime) / 1000);
        double kbps = s.bytes() * 8.0 / 1000.0 / secs;
        String text = String.format(Locale.US, "→ %s:%d  已发 %d 包  %.0f kbps",
                host, port, s.packets(), kbps);
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) {
            nm.notify(NOTIFICATION_ID, buildNotification(text));
        }
    }

    @Override
    public void onDestroy() {
        shutdown("已停止");
        instance = null;
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
