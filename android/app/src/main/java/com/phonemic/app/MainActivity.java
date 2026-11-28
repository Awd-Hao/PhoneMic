package com.phonemic.app;

import android.Manifest;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.media.MediaRecorder;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.EditText;
import android.widget.Spinner;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import androidx.appcompat.app.AppCompatActivity;
import androidx.core.content.ContextCompat;

/**
 * 主界面：配置目标 IP / 采样率 / 采集来源，开始或停止发送。
 */
public class MainActivity extends AppCompatActivity implements MicService.Listener {

    private static final int RATE_OPTIONS[] = {48000, 44100, 32000, 16000};

    /** 采集来源可选值：显示名 + MediaRecorder 常量。 */
    private static final String SOURCE_NAMES[] = {
            "默认（语音识别，多数情况最好）",
            "麦克风（原始，可能带回声）",
            "语音通话（带硬件降噪/回声消除）",
            "未处理（最原始，部分机型不支持）",
            "摄像机",
    };
    private static final int SOURCE_VALUES[] = {
            MediaRecorder.AudioSource.DEFAULT,
            MediaRecorder.AudioSource.MIC,
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            MediaRecorder.AudioSource.UNPROCESSED,
            MediaRecorder.AudioSource.CAMCORDER,
    };

    private static final String TRANSPORT_NAMES[] = {
            "UDP（低延迟，推荐）",
            "TCP（不丢包，弱网用）",
    };
    private static final String TRANSPORT_VALUES[] = {"udp", "tcp"};

    private EditText editIp;
    private EditText editPort;
    private EditText editAuth;
    private Spinner spinRate;
    private Spinner spinSource;
    private Spinner spinTransport;
    private Button btnStart;
    private TextView textStatus;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(R.layout.activity_main);

        editIp = findViewById(R.id.editIp);
        editPort = findViewById(R.id.editPort);
        editAuth = findViewById(R.id.editAuth);
        spinRate = findViewById(R.id.spinRate);
        spinSource = findViewById(R.id.spinSource);
        spinTransport = findViewById(R.id.spinTransport);
        btnStart = findViewById(R.id.btnStart);
        textStatus = findViewById(R.id.textStatus);

        setupSpinners();
        loadPrefs();

        btnStart.setOnClickListener(v -> onToggle());
    }

    // ------------------------------------------------------------ 初始化界面
    private void setupSpinners() {
        List<String> rates = new ArrayList<>();
        for (int r : RATE_OPTIONS) {
            rates.add(r + " Hz");
        }
        spinRate.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, rates));
        spinSource.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, SOURCE_NAMES));
        spinTransport.setAdapter(new ArrayAdapter<>(this,
                android.R.layout.simple_spinner_dropdown_item, TRANSPORT_NAMES));
        spinTransport.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                applyDefaultPort(TRANSPORT_VALUES[position]);
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {
            }
        });
    }

    /**
     * 两种传输方式用不同端口。只在输入框为空、或还是另一种方式的默认端口时才改，
     * 避免把用户手填的端口覆盖掉。
     */
    private void applyDefaultPort(String transport) {
        boolean tcp = "tcp".equals(transport);
        int target = tcp ? ControlProtocol.DEFAULT_TCP_PORT : ControlProtocol.DEFAULT_UDP_PORT;
        int other = tcp ? ControlProtocol.DEFAULT_UDP_PORT : ControlProtocol.DEFAULT_TCP_PORT;
        editPort.setHint(String.valueOf(target));
        String current = editPort.getText().toString().trim();
        if (current.isEmpty() || String.valueOf(other).equals(current)) {
            editPort.setText(String.valueOf(target));
        }
    }

    private void loadPrefs() {
        editIp.setText(Prefs.host(this));
        editPort.setText(String.valueOf(Prefs.port(this)));
        editAuth.setText(Prefs.auth(this));
        spinRate.setSelection(indexOf(RATE_OPTIONS, Prefs.rate(this)));
        spinSource.setSelection(indexOf(SOURCE_VALUES, Prefs.source(this)));
        spinTransport.setSelection(indexOf(TRANSPORT_VALUES, Prefs.transport(this)));
    }

    private static int indexOf(int[] arr, int value) {
        for (int i = 0; i < arr.length; i++) {
            if (arr[i] == value) {
                return i;
            }
        }
        return 0;
    }

    private static int indexOf(String[] arr, String value) {
        for (int i = 0; i < arr.length; i++) {
            if (arr[i].equals(value)) {
                return i;
            }
        }
        return 0;
    }

    // ------------------------------------------------------------ 开始 / 停止
    private void onToggle() {
        if (MicService.isRunningNow()) {
            MicService.stop(this);
            return;
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            Toast.makeText(this, "缺少麦克风权限", Toast.LENGTH_LONG).show();
            startActivity(new Intent(this, PermissionsActivity.class));
            return;
        }
        String host = editIp.getText().toString().trim();
        if (TextUtils.isEmpty(host)) {
            Toast.makeText(this, "请先填电脑 IP（PC 端启动后界面顶部会显示）", Toast.LENGTH_LONG).show();
            return;
        }
        int port;
        try {
            port = Integer.parseInt(editPort.getText().toString().trim());
        } catch (NumberFormatException e) {
            Toast.makeText(this, "端口不是数字", Toast.LENGTH_SHORT).show();
            return;
        }
        if (!isOnWifi()) {
            Toast.makeText(this, "提示：当前似乎不是 WiFi 网络，可能连不上电脑", Toast.LENGTH_LONG).show();
        }
        persist();
        int rate = RATE_OPTIONS[spinRate.getSelectedItemPosition()];
        int source = SOURCE_VALUES[spinSource.getSelectedItemPosition()];
        String transport = TRANSPORT_VALUES[spinTransport.getSelectedItemPosition()];
        textStatus.setText("正在启动…");
        MicService.clearError();
        MicService.setListener(this);
        MicService.start(this, host, port, editAuth.getText().toString().trim(), rate, source, transport);
    }

    private boolean isOnWifi() {
        try {
            ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
            if (cm == null) {
                return true;
            }
            Network active = cm.getActiveNetwork();
            LinkProperties lp = cm.getLinkProperties(active);
            return lp != null && lp.getInterfaceName() != null && lp.getInterfaceName().startsWith("wlan");
        } catch (Exception e) {
            return true;
        }
    }

    private void persist() {
        int port;
        try {
            port = Integer.parseInt(editPort.getText().toString().trim());
        } catch (NumberFormatException e) {
            port = ControlProtocol.DEFAULT_UDP_PORT;
        }
        Prefs.get(this).edit()
                .putString(Prefs.KEY_HOST, editIp.getText().toString().trim())
                .putInt(Prefs.KEY_PORT, port)
                .putString(Prefs.KEY_AUTH, editAuth.getText().toString().trim())
                .putInt(Prefs.KEY_RATE, RATE_OPTIONS[spinRate.getSelectedItemPosition()])
                .putInt(Prefs.KEY_SOURCE, SOURCE_VALUES[spinSource.getSelectedItemPosition()])
                .putString(Prefs.KEY_TRANSPORT, TRANSPORT_VALUES[spinTransport.getSelectedItemPosition()])
                .apply();
    }

    // ------------------------------------------------------------ 服务回调
    @Override
    public void onStatus(String status, long packets, long bytes, String channel, String error) {
        String text = status + "\n已发送 " + packets + " 包 / "
                + String.format(Locale.US, "%.1f MB", bytes / 1048576.0);
        if (error != null && !error.isEmpty()) {
            text += "\n⚠ " + error;
        }
        textStatus.setText(text);
    }

    @Override
    public void onStateChanged(boolean running) {
        btnStart.setText(running ? "停止发送" : "开始发送");
        setInputsEnabled(!running);
        if (running) {
            textStatus.setText("正在发送…");
        } else if (textStatus.getText() == null
                || !textStatus.getText().toString().startsWith("启动失败")) {
            textStatus.setText("未开始");
        }
    }

    private void setInputsEnabled(boolean enabled) {
        editIp.setEnabled(enabled);
        editPort.setEnabled(enabled);
        editAuth.setEnabled(enabled);
        spinRate.setEnabled(enabled);
        spinSource.setEnabled(enabled);
        spinTransport.setEnabled(enabled);
    }

    @Override
    protected void onResume() {
        super.onResume();
        MicService.setListener(this);
        boolean running = MicService.isRunningNow();
        onStateChanged(running);
        // 服务启动失败时不会留着自己跑（避免用户以为在发送），所以回到界面要把原因说清楚，
        // 否则用户只看到"点了开始发送，App 自己退出了"，无从下手。
        String err = MicService.lastError();
        if (!running && err != null && !err.isEmpty()) {
            textStatus.setText("启动失败：\n" + err + "\n\n改好后点「开始发送」重试。");
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        MicService.setListener(null);
    }

    @Override
    protected void onDestroy() {
        MicService.setListener(null);
        super.onDestroy();
    }
}
