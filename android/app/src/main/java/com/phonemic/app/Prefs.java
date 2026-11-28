package com.phonemic.app;

import android.content.Context;
import android.content.SharedPreferences;

/** 设置持久化。 */
public final class Prefs {

    private static final String FILE = "phonemic";

    public static final String KEY_HOST = "host";
    public static final String KEY_PORT = "port";
    public static final String KEY_AUTH = "auth";
    public static final String KEY_RATE = "rate";
    public static final String KEY_SOURCE = "source";
    public static final String KEY_TRANSPORT = "transport";

    private Prefs() {
    }

    public static SharedPreferences get(Context ctx) {
        return ctx.getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public static String host(Context ctx) {
        return get(ctx).getString(KEY_HOST, "");
    }

    public static int port(Context ctx) {
        return get(ctx).getInt(KEY_PORT, ControlProtocol.DEFAULT_UDP_PORT);
    }

    public static String auth(Context ctx) {
        return get(ctx).getString(KEY_AUTH, "");
    }

    public static int rate(Context ctx) {
        return get(ctx).getInt(KEY_RATE, 48000);
    }

    public static int source(Context ctx) {
        return get(ctx).getInt(KEY_SOURCE, 0);
    }

    public static String transport(Context ctx) {
        return get(ctx).getString(KEY_TRANSPORT, "udp");
    }
}
