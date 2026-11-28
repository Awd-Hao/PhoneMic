package com.phonemic.app;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;

import android.content.Intent;
import android.os.Looper;

import java.util.concurrent.TimeUnit;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.RuntimeEnvironment;
import org.robolectric.android.controller.ServiceController;
import org.robolectric.annotation.Config;
import org.robolectric.shadows.ShadowLooper;

/**
 * 服务启动失败时的行为回归。
 *
 * <p>背景一：早期版本在"麦克风打不开 / 建连失败"时会直接 {@code stopSelf()}，
 * 服务一自杀界面就整个消失，用户只看到"点了开始发送，App 自动退出"。
 * 现在的要求是：失败时服务不自杀，把原因记录下来供界面显示。
 *
 * <p>背景二：建网络连接**必须**在后台线程，否则 Android 抛
 * {@code NetworkOnMainThreadException}（曾经因此每次启动都失败）。
 * 所以 {@code startCommand()} 返回时错误可能还没产生，断言前必须等异步回调。
 */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class ServiceStartupTest {

    /** 等待异步启动流程产生结果（错误或成功），最多约 5 秒。 */
    private void awaitStartOutcome() {
        long deadline = System.currentTimeMillis() + 5000;
        while (System.currentTimeMillis() < deadline) {
            ShadowLooper.idleMainLooper();
            if (!MicService.lastError().isEmpty() || MicService.isRunningNow()) {
                return;
            }
            try {
                Thread.sleep(50);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
        }
    }

    private Intent startIntent(String host, int port) {
        Intent i = new Intent(RuntimeEnvironment.getApplication(), MicService.class);
        i.setAction(MicService.ACTION_START);
        i.putExtra(MicService.EXTRA_HOST, host);
        i.putExtra(MicService.EXTRA_PORT, port);
        i.putExtra(MicService.EXTRA_AUTH, "");
        i.putExtra(MicService.EXTRA_RATE, 48000);
        i.putExtra(MicService.EXTRA_SOURCE, 0);
        i.putExtra(MicService.EXTRA_TRANSPORT, "udp");
        return i;
    }

    /**
     * 主机名无法解析时，服务必须留在原地并记录错误，而不是自杀。
     *
     * <p>这就是"点了开始发送，App 自动退出"的复现场景。
     */
    @Test
    public void serviceSurvivesBadHostAndRecordsError() {
        ServiceController<MicService> controller =
                Robolectric.buildService(MicService.class, startIntent("这不是合法主机名!!", 47777));
        MicService service = controller.create().get();
        assertNotNull("服务应被创建", service);

        controller.startCommand(0, 0);
        awaitStartOutcome();

        assertFalse("失败后不应对外声称正在发送", MicService.isRunningNow());
        String err = MicService.lastError();
        assertTrue("应记录失败原因供界面显示，实际为：[" + err + "]",
                err != null && !err.isEmpty());

        controller.destroy();
    }

    /** 用户重试时应能清掉上一次的错误。 */
    @Test
    public void clearErrorResetsRecordedMessage() {
        ServiceController<MicService> controller =
                Robolectric.buildService(MicService.class, startIntent("!!bad!!", 47777));
        controller.create().startCommand(0, 0);
        awaitStartOutcome();
        assertFalse("应先产生一条错误", MicService.lastError().isEmpty());

        MicService.clearError();
        assertTrue("clearError 后不应再有旧错误", MicService.lastError().isEmpty());

        controller.destroy();
    }

    /** ACTION_STOP 必须能停下服务，且不残留"正在发送"状态。 */
    @Test
    public void stopActionStopsService() {
        MicService svc = Robolectric.buildService(MicService.class).create().get();
        Intent stop = new Intent(RuntimeEnvironment.getApplication(), MicService.class);
        stop.setAction(MicService.ACTION_STOP);
        svc.onStartCommand(stop, 0, 0);
        assertFalse(MicService.isRunningNow());
    }

    /** 失败原因必须能指导用户，而不是只丢一个异常类名。 */
    @Test
    public void failureMessageExplainsWhichStageFailed() {
        ServiceController<MicService> controller =
                Robolectric.buildService(MicService.class, startIntent("这不是合法主机名!!", 47777));
        controller.create().startCommand(0, 0);
        awaitStartOutcome();
        String err = MicService.lastError();
        System.out.println("[测试诊断] 失败原因 = [" + err + "]");
        assertFalse("应记录失败原因", err.isEmpty());
        assertTrue("应说明是哪一环失败（如「无法建立连接」「无法打开麦克风」），实际为：[" + err + "]",
                err.startsWith("无法") || err.contains("失败"));
        assertTrue("应带上具体原因便于排查，实际为：[" + err + "]",
                err.contains("解析") || err.contains("超时") || err.contains("Exception")
                        || err.contains("占用") || err.contains("权限"));
        controller.destroy();
    }

    /**
     * 服务回调界面**必须发生在主线程**。
     *
     * <p>回归背景：采集线程（onFrame）曾直接调用 listener 更新 TextView，
     * 抛 {@code CalledFromWrongThreadException: Only the original thread that created
     * a view hierarchy}，而该异常又被采集线程的 catch(Throwable) 包装成
     * "采集线程异常"，看起来像麦克风故障。
     *
     * <p>这里从一个**后台线程**发起通知，断言回调最终落在主线程上。
     */
    @Test
    public void listenerCallbacksAreMarshalledToMainThread() throws Exception {
        final MicService[] holder = new MicService[1];
        final java.util.List<Boolean> onMainThread = new java.util.concurrent.CopyOnWriteArrayList<>();
        final java.util.concurrent.CountDownLatch latch = new java.util.concurrent.CountDownLatch(1);

        MicService.setListener(new MicService.Listener() {
            @Override
            public void onStatus(String status, long packets, long bytes, String channel, String error) {
                onMainThread.add(Looper.myLooper() == Looper.getMainLooper());
                latch.countDown();
            }

            @Override
            public void onStateChanged(boolean running) {
                onMainThread.add(Looper.myLooper() == Looper.getMainLooper());
            }
        });

        ServiceController<MicService> controller =
                Robolectric.buildService(MicService.class, startIntent("!!bad!!", 47777));
        holder[0] = controller.create().get();

        // 从一个明确的后台线程触发失败上报
        Thread worker = new Thread(() -> holder[0].onError("模拟采集线程抛出的错误"));
        worker.start();
        worker.join(2000);
        latch.await(3, TimeUnit.SECONDS);

        // 让主线程把 post 出来的任务跑完
        ShadowLooper.idleMainLooper();

        assertFalse("应至少收到一次回调", onMainThread.isEmpty());
        assertTrue("回调必须全部发生在主线程，实际记录=" + onMainThread,
                onMainThread.stream().allMatch(Boolean::booleanValue));

        MicService.setListener(null);
        controller.destroy();
    }
}
