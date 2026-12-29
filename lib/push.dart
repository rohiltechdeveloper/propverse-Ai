import 'dart:async';
import 'dart:convert';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import 'core/api.dart';
import 'screens/booking_detail_screen.dart';
import 'firebase_options.dart';

String? _sent; // login + phone token already saved on the server

/// Android push notifications. Closed-app messages are shown by the phone itself.
Future<void> startPush(GlobalKey<NavigatorState> navKey) async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return;
  try {
    await Firebase.initializeApp(options: DefaultFirebaseOptions.currentPlatform);
    final messaging = FirebaseMessaging.instance;
    await messaging.requestPermission();
    debugPrint('FCM TOKEN: ${await messaging.getToken()}');

    // The user may log in later, so keep checking.
    Future<void> save() async {
      final login = Api.token;
      if (login == null) return;
      try {
        final phone = await messaging.getToken();
        if (phone == null || _sent == '$login|$phone') return;
        final res = await http.post(
          Uri.parse('${Api.baseUrl}/push/token'),
          headers: {
            'Authorization': 'Bearer $login',
            'Content-Type': 'application/json',
          },
          body: jsonEncode({'token': phone}),
        );
        if (res.statusCode == 200) _sent = '$login|$phone';
      } catch (_) {} // server off: try again on the next tick
    }

    save();
    Timer.periodic(const Duration(seconds: 10), (_) => save());

    // Tapped notification (app in background / closed) -> open that booking.
    void open(RemoteMessage? m) {
      final id = int.tryParse('${m?.data['booking_id'] ?? ''}');
      if (id == null || Api.token == null) return;
      navKey.currentState?.push(
          MaterialPageRoute(builder: (_) => BookingDetailScreen(id: id)));
    }

    FirebaseMessaging.onMessageOpenedApp.listen(open);
    Future.delayed(const Duration(milliseconds: 1500),
        () async => open(await messaging.getInitialMessage()));

    // App open: Android shows nothing by itself, so show a message bar.
    FirebaseMessaging.onMessage.listen((m) {
      Api.notify(); // refresh the bell count
      final context = navKey.currentContext;
      final n = m.notification;
      if (context == null || !context.mounted || n == null) return;
      ScaffoldMessenger.maybeOf(context)
          ?.showSnackBar(SnackBar(content: Text('${n.title ?? ''}\n${n.body ?? ''}'.trim())));
    });
  } catch (e) {
    debugPrint('Push setup failed: $e'); // the app still works without push
  }
}