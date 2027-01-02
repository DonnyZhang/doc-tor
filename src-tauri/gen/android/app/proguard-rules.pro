# Add project specific ProGuard rules here.
# You can control the set of applied configuration files using the
# proguardFiles setting in build.gradle.
#
# For more details, see
#   http://developer.android.com/guide/developing/tools/proguard.html

# If your project uses WebView with JS, uncomment the following
# and specify the fully qualified class name to the JavaScript interface
# class:
#-keepclassmembers class fqcn.of.javascript.interface.for.webview {
#   public *;
#}

# Uncomment this to preserve the line number information for
# debugging stack traces.
#-keepattributes SourceFile,LineNumberTable

# If you keep the line number information, uncomment this to
# hide the original source file name.
#-renamesourcefileattribute SourceFile

# 保留 Tauri Android 插件运行时反射所需的注解元数据与泛型签名
-keepattributes RuntimeVisibleAnnotations,Signature,InnerClasses,EnclosingMethod
-keep @interface app.tauri.annotation.** { *; }

# 保留 Tauri Android 插件反射入口、命令与参数反序列化类，防止发布包 R8 混淆裁剪
-keep @app.tauri.annotation.TauriPlugin class com.doctor.app.** { *; }
-keep class com.doctor.app.GoogleOAuthPlugin {
    public <init>(android.app.Activity);
}
-keepclasseswithmembers class com.doctor.app.** {
    @app.tauri.annotation.Command <methods>;
    @app.tauri.annotation.ActivityCallback <methods>;
}
-keep @app.tauri.annotation.InvokeArg class com.doctor.app.** {
    *;
}
-keepclassmembers @app.tauri.annotation.InvokeArg class com.doctor.app.** {
    public <init>();
    <fields>;
    <methods>;
}
