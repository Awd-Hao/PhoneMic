plugins {
    id("com.android.application")
}

android {
    namespace = "com.phonemic.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.phonemic.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 2
        versionName = "1.1.0"
        resValue("string", "app_name_short", "PhoneMic")
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
        }
        release {
            isMinifyEnabled = false
            // 用仓库内的固定 debug 签名，保证 APK 可直接安装（自用工具无需正式签名）
            signingConfig = signingConfigs.getByName("debug")
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        resources.excludes += setOf("META-INF/*.kotlin_module")
    }

    lint {
        abortOnError = false
    }

    testOptions {
        unitTests {
            isIncludeAndroidResources = true
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.12.0")
    implementation("androidx.appcompat:appcompat:1.6.1")

    // appcompat 传递依赖会带上 kotlin-stdlib-jdk7/jdk8 老版本（1.6.0），
    // 与 core-ktx 带来的 kotlin-stdlib 1.8.22 里的同名类冲突。
    // 自 Kotlin 1.8 起 jdk7/jdk8 已合并进 stdlib，这里把它们统一到同一版本消除重复类。
    constraints {
        implementation("org.jetbrains.kotlin:kotlin-stdlib-jdk7:1.9.24")
        implementation("org.jetbrains.kotlin:kotlin-stdlib-jdk8:1.9.24")
        implementation("org.jetbrains.kotlin:kotlin-stdlib:1.9.24")
    }

    // 在 JVM 上跑 Android 组件，用于验证"主题/布局能否真正加载"
    // —— 这类运行时校验编译期不检查，正是"一打开就闪退"的藏身处。
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.11.1")
    testImplementation("androidx.test:core:1.5.0")
    testImplementation("androidx.test.ext:junit:1.1.5")
}
