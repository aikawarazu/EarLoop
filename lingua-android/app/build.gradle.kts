import java.security.MessageDigest

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.lingua.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.lingua.app"
        minSdk = 26
        targetSdk = 34
        versionCode = 56
        versionName = "1.5.39"
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }

    buildTypes {
        debug {
            isMinifyEnabled = false
            buildConfigField("boolean", "ENABLE_VERBOSE_TRACE", "true")
        }
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("debug")
            buildConfigField("boolean", "ENABLE_VERBOSE_TRACE", "false")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
    packaging {
        resources.excludes += setOf(
            "/META-INF/{AL2.0,LGPL2.1}",
            "META-INF/DEPENDENCIES",
            "META-INF/LICENSE*"
        )
    }
}

/**
 * assembleRelease 结束后生成 version.json：
 * serve.py 的 /api/app/version 直接读它，不用解析 APK 二进制。
 * 说明文字可通过 -PupdateNotes="..." 传入。
 */
val updateMetaDir = layout.buildDirectory.dir("outputs/apk/release")
val appVersionCode = android.defaultConfig.versionCode ?: 1
val appVersionName = android.defaultConfig.versionName ?: "0"

tasks.register("writeUpdateMeta") {
    doLast {
        val dir = updateMetaDir.get().asFile
        val apk = File(dir, "app-release.apk")
        if (!apk.isFile) return@doLast
        val digest = MessageDigest.getInstance("SHA-256")
        apk.inputStream().use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                val n = input.read(buf)
                if (n <= 0) break
                digest.update(buf, 0, n)
            }
        }
        val sha = digest.digest().joinToString("") { "%02x".format(it) }
        val notes = ((project.findProperty("updateNotes") as String?) ?: "")
            .replace("\\", "\\\\")
            .replace("\"", "\\\"")
        val json = """
            {
              "schemaVersion": 1,
              "kind": "lingua-app-update",
              "packageName": "com.lingua.app",
              "versionCode": $appVersionCode,
              "versionName": "$appVersionName",
              "apk": "app-release.apk",
              "size": ${apk.length()},
              "sha256": "$sha",
              "notes": "$notes",
              "mandatory": false
            }
        """.trimIndent()
        File(dir, "version.json").writeText(json, Charsets.UTF_8)
    }
}

// assembleRelease 由 AGP 在配置阶段后期创建，用 matching 延迟绑定，避免 named() 直接报找不到
tasks.matching { it.name == "assembleRelease" }.configureEach {
    finalizedBy("writeUpdateMeta")
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.10.01"))
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.6")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")
    implementation("androidx.media3:media3-common:1.4.1")
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-session:1.4.1")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")
    debugImplementation("androidx.compose.ui:ui-tooling")
}
