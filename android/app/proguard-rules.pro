# R8 compresses the app's code since 2026-12-26: Google Play asks for it from 2027-02-15 (at least 25% shrinking, optimization and
# obfuscation, measured on the bundle). It removes and renames whatever it does not see being used; everything below is found BY NAME
# while the app runs. scripts/verify-android-r8.py checks the finished build and stops it when one of these is gone.
# Keep rules narrow: a rule for a whole package takes it out of the compression.

# Capacitor finds a plugin, its methods and its permissions by their annotations. Without these rules R8 drops the annotation types and
# the app closes itself at the start (tried). Taken from @capacitor/android 8.6.0; we are on 8.4.3. Superfluous after that upgrade.
-keep @interface com.getcapacitor.annotation.** { *; }
-keep @interface com.getcapacitor.PluginMethod { *; }
-keepclassmembers class * extends com.getcapacitor.Plugin {
    @com.getcapacitor.annotation.ActivityCallback <methods>;
    @com.getcapacitor.annotation.PermissionCallback <methods>;
}

# The number on the app's icon: ShortcutBadger creates the class for the phone's brand by reflection and swallows every error. Its own
# rules forget Samsung, Huawei, Oppo, Vivo, Asus and ZTE: there the number would just never appear.
-keep class * implements me.leolin.shortcutbadger.Badger { <init>(); }
