plugins {
    id("com.android.application")
}

android {
    namespace = "com.xgpt.os"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.xgpt.os"
        minSdk = 24
        targetSdk = 34
        versionCode = 100
        versionName = "1.0.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Release signing is intentionally left to the project owner;
            // only the local debug key is produced by the Termux pipeline.
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_1_8
        targetCompatibility = JavaVersion.VERSION_1_8
    }
}
