package com.phonemic.app;

import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import android.app.Activity;

import androidx.appcompat.app.AppCompatActivity;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;

/**
 * 启动期崩溃的回归测试。
 *
 * <p>背景：本项目曾经"一打开就闪退"，原因是 Activity 继承了 {@link AppCompatActivity}，
 * 但主题继承的是原生 {@code android:Theme.Material.*}。AppCompatActivity 在 onCreate 里
 * 会强制校验主题必须是 Theme.AppCompat 的后代，否则抛 IllegalStateException。
 *
 * <p>这类问题**编译期完全不报错**，只有真正启动 Activity 才会暴露，所以必须靠本测试兜住。
 */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 34)
public class AppLaunchTest {

    /**
     * 直接用 {@link AppCompatActivity} 做一次真实启动探测。
     *
     * <p>这是最能复现"闪退"的断言：AppCompatActivity.onCreate 会执行
     * {@code getTheme().applyStyle(...)} 并校验主题是否为 Theme.AppCompat 后代，
     * 主题不合法时它直接抛 IllegalStateException。启动这个探针 Activity 就等于
     * 让 AppCompat 亲自做一次校验。
     */
    @Test
    public void appCompatThemeCheckPasses() {
        try {
            ActivityController<ProbeActivity> c =
                    Robolectric.buildActivity(ProbeActivity.class).setup();
            assertNotNull("AppCompatActivity 探针应能启动", c.get());
        } catch (IllegalStateException e) {
            fail("主题不是 Theme.AppCompat 的后代，真机上会闪退：" + e.getMessage());
        } catch (Exception e) {
            fail("AppCompatActivity 启动失败：" + e);
        }
    }

    /** 启动探测用的 Activity，无布局，纯粹用来触发 AppCompat 的主题校验。 */
    public static class ProbeActivity extends AppCompatActivity {
    }

    /** PermissionsActivity 必须能走完 onCreate（闪退就发生在这里）。 */
    @Test
    public void permissionsActivityStarts() {
        try {
            ActivityController<PermissionsActivity> c =
                    Robolectric.buildActivity(PermissionsActivity.class).setup();
            assertNotNull("PermissionsActivity 应被创建", c.get());
        } catch (Exception e) {
            fail("PermissionsActivity 启动失败：" + e);
        }
    }

    /** MainActivity 的布局必须能真正 inflate（含 Spinner/EditText/ScrollView）。 */
    @Test
    public void mainActivityStartsAndInflatesLayout() {
        try {
            ActivityController<MainActivity> c =
                    Robolectric.buildActivity(MainActivity.class).setup();
            MainActivity activity = c.get();
            assertNotNull("MainActivity 应被创建", activity);
            assertNotNull("布局应 inflate 成功",
                    activity.findViewById(R.id.editIp));
            assertNotNull("端口输入框应存在", activity.findViewById(R.id.editPort));
            assertNotNull("采样率下拉应存在", activity.findViewById(R.id.spinRate));
            assertNotNull("采集来源下拉应存在", activity.findViewById(R.id.spinSource));
            assertNotNull("传输方式下拉应存在", activity.findViewById(R.id.spinTransport));
            assertNotNull("开始按钮应存在", activity.findViewById(R.id.btnStart));
            assertNotNull("状态文本应存在", activity.findViewById(R.id.textStatus));
        } catch (Exception e) {
            fail("MainActivity 启动或布局 inflate 失败：" + e);
        }
    }

    /** 两个界面都必须真的是 AppCompatActivity 子类（否则主题要求就不成立）。 */
    @Test
    public void activitiesExtendAppCompat() {
        assertTrue(AppCompatActivity.class.isAssignableFrom(PermissionsActivity.class));
        assertTrue(AppCompatActivity.class.isAssignableFrom(MainActivity.class));
        assertTrue(Activity.class.isAssignableFrom(MainActivity.class));
    }
}
