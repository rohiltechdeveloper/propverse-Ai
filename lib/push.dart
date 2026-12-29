import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';

import 'core/api.dart';
import 'firebase_options.dart';

/// Registers this phone for new-job notifications (Android only).
Future<void> startPush() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return;
  try {
    await Firebase.initializeApp(options: DefaultFirebaseOptions.currentPlatform);
    final messaging = FirebaseMessaging.instance;
    await messaging.requestPermission();
    final token = await messaging.getToken();
    if (token != null) await Api.saveDeviceToken(token);
    messaging.onTokenRefresh.listen(Api.saveDeviceToken);
    FirebaseMessaging.onMessage.listen((_) => Api.notify());
  } catch (e) {
    debugPrint('Push setup failed: $e');
  }
}
