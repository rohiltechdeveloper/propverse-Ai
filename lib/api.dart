import 'dart:convert';

import 'package:flutter/foundation.dart' show kIsWeb;
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class Api {
  // Chrome: localhost | Android emulator: 10.0.2.2
  // Real phone: 'http://<PC-IP>:8000' (same WiFi) or your live server URL
  static String get baseUrl =>
      kIsWeb ? 'http://localhost:8000' : 'http://10.0.2.2:8000';

  static String? token;
  static Map<String, dynamic>? user;

  /// Set in main.dart: called when the token expires (401).
  static void Function()? onExpired;

  static bool get isProvider => user?['role'] == 'service_provider';

  // ---------------------------------------------------------------- core
  static Future<http.Response> _send(http.Request req) async {
    try {
      return await http.Response.fromStream(await req.send());
    } catch (_) {
      throw Exception(
        'Unable to connect to the server. Please check your internet connection or backend server',
      );
    }
  }

  static Future<dynamic> _req(
    String method,
    String path, {
    Map<String, dynamic>? body,
  }) async {
    final req = http.Request(method, Uri.parse('$baseUrl$path'));
    req.headers['Content-Type'] = 'application/json';
    if (token != null) req.headers['Authorization'] = 'Bearer $token';
    if (body != null) req.body = jsonEncode(body);

    final r = await _send(req);

    if (r.statusCode == 401 && token != null) {
      await logout();
      onExpired?.call();
      throw Exception('Session expired. Please log in again');
    }
    if (r.statusCode < 200 || r.statusCode >= 300) {
      String msg = 'Error ${r.statusCode}';
      try {
        final d = jsonDecode(r.body)['detail'];
        if (d is String) {
          msg = d;
        } else if (d is List && d.isNotEmpty) {
          msg = (d.first['msg'] ?? msg).toString();
        }
      } catch (_) {}
      throw Exception(msg);
    }
    return r.body.isEmpty ? null : jsonDecode(r.body);
  }

  // ------------------------------------------------------------- session
  static Future<void> _saveSession() async {
    final p = await SharedPreferences.getInstance();
    await p.setString('token', token ?? '');
    await p.setString('user', jsonEncode(user));
  }

  static Future<void> _start(Map<String, dynamic> d) async {
    final role = d['user']['role'];
    if (role != 'service_provider') {
      throw Exception(
        'This app is only for service professionals. Please use a professional account',
      );
    }
    token = d['access_token'];
    user = Map<String, dynamic>.from(d['user']);
    await _saveSession();
  }

  static Future<bool> restoreSession() async {
    final p = await SharedPreferences.getInstance();
    final t = p.getString('token');
    final u = p.getString('user');
    if (t == null || t.isEmpty || u == null) return false;
    token = t;
    user = Map<String, dynamic>.from(jsonDecode(u));
    // Clear any old customer session
    if (!isProvider) {
      await logout();
      return false;
    }
    try {
      final d = await _req('GET', '/api/auth/me');
      user = Map<String, dynamic>.from(d);
      await _saveSession();
      return true;
    } catch (_) {
      // 401 -> logout() already cleared the token. Network error -> keep session.
      return token != null;
    }
  }

  static Future<void> logout() async {
    token = null;
    user = null;
    final p = await SharedPreferences.getInstance();
    await p.clear();
  }

  // ---------------------------------------------------------------- auth
  static Future<void> login(String email, String password) async {
    final d = await _req(
      'POST',
      '/api/auth/login',
      body: {'email': email, 'password': password},
    );
    await _start(Map<String, dynamic>.from(d));
  }

  static Future<void> registerProvider({
    required String name,
    required String phone,
    required String email,
    required String password,
    required String serviceType,
  }) async {
    final d = await _req(
      'POST',
      '/api/auth/register-provider',
      body: {
        'name': name,
        'phone': phone,
        'email': email,
        'password': password,
        'service_type': serviceType,
      },
    );
    await _start(Map<String, dynamic>.from(d));
  }

  static Future<void> updateProfile(String name, String phone) async {
    final d = await _req(
      'PUT',
      '/api/auth/me',
      body: {'name': name, 'phone': phone},
    );
    user = Map<String, dynamic>.from(d);
    await _saveSession();
  }

  static Future<void> changePassword(String oldPw, String newPw) async {
    await _req(
      'PUT',
      '/api/auth/change-password',
      body: {'old_password': oldPw, 'new_password': newPw},
    );
  }

  // ------------------------------------------------------------ provider
  // This endpoint returns only the jobs of this provider
  static Future<List<dynamic>> myJobs() async =>
      List<dynamic>.from(await _req('GET', '/api/maintenance'));

  static Future<List<dynamic>> availableJobs() async =>
      List<dynamic>.from(await _req('GET', '/api/jobs/available'));

  static Future<void> acceptJob(int id) async {
    await _req('PUT', '/api/jobs/$id/accept');
  }

  static Future<void> updateStatus(int id, String status) async {
    await _req('PUT', '/api/maintenance/$id/status?status=$status');
  }

  static Future<Map<String, dynamic>> providerStats() async =>
      Map<String, dynamic>.from(await _req('GET', '/api/providers/me/stats'));
}
