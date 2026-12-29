import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'models.dart';

class ApiException implements Exception {
  final String message;
  final int? status;
  ApiException(this.message, [this.status]);
  @override
  String toString() => message;
}

/// Everything the customer app needs: login, register, profile, bookings.
/// Override the server with:  flutter run --dart-define=API_URL=http://192.168.x.x:8000/api
class Api {
  static const _envUrl = String.fromEnvironment('API_URL');
  static String get baseUrl => _envUrl.isNotEmpty
      ? _envUrl
      : (kIsWeb ? 'http://localhost:8000/api' : 'http://10.0.2.2:8000/api');

  static const _tokenKey = 'pv_customer_token';
  static String? token;
  static Map<String, dynamic> user = {};

  /// Set in main.dart: called when the server says the session is no longer valid.
  static VoidCallback? onUnauthorized;

  /// Bump after any change so lists reload.
  static final ValueNotifier<int> refresh = ValueNotifier<int>(0);
  static void notify() => refresh.value++;

  // ---------- user helpers ----------
  static String get name {
    for (final k in ['name', 'full_name', 'username']) {
      final v = user[k]?.toString().trim() ?? '';
      if (v.isNotEmpty) return v;
    }
    final e = user['email']?.toString() ?? '';
    return e.contains('@') ? e.split('@').first : 'Customer';
  }

  static String get firstName => name.split(' ').first;
  static String get email => user['email']?.toString() ?? '';
  static String get phone => (user['phone'] ?? user['mobile'] ?? '').toString();

  // ---------- session ----------
  static Future<bool> restore() async {
    final p = await SharedPreferences.getInstance();
    token = p.getString(_tokenKey);
    if (token == null) return false;
    try {
      await _loadMe();
      return true;
    } catch (_) {
      await logout();
      return false;
    }
  }

  static Future<void> _loadMe() async {
    final m = await _send('GET', '/auth/me');
    user = (m is Map && m['user'] is Map)
        ? Map<String, dynamic>.from(m['user'] as Map)
        : Map<String, dynamic>.from(m as Map);
  }

  static Future<void> login(String email, String password) async {
    dynamic r;
    try {
      r = await _send('POST', '/auth/login',
          body: {'email': email, 'password': password}, auth: false);
    } on ApiException catch (e) {
      // Some backends use the OAuth2 form (username/password) instead of JSON.
      if (e.status == 422 || e.status == 415 || e.status == 400) {
        r = await _send('POST', '/auth/login',
            form: {'username': email, 'password': password}, auth: false);
      } else {
        rethrow;
      }
    }
    final t = (r is Map ? (r['access_token'] ?? r['token']) : null)?.toString();
    if (t == null) throw ApiException('Login failed. Please try again.');
    token = t;
    final p = await SharedPreferences.getInstance();
    await p.setString(_tokenKey, t);
    try {
      await _loadMe();
    } catch (_) {
      user = (r is Map && r['user'] is Map)
          ? Map<String, dynamic>.from(r['user'] as Map)
          : {'email': email};
    }
    final role = (user['role'] ?? '').toString();
    if (role == 'technician') {
      await logout();
      throw ApiException(
          'This is the customer app. Service professionals please use the Propverse Pro app.');
    }
  }

  static Future<void> register({
    required String name,
    required String phone,
    required String email,
    required String password,
  }) async {
    await _send('POST', '/auth/register', auth: false, body: {
      'name': name,
      'full_name': name,
      'phone': phone,
      'email': email,
      'password': password,
      'role': 'tenant',
    });
  }

  static Future<void> logout() async {
    token = null;
    user = {};
    final p = await SharedPreferences.getInstance();
    await p.remove(_tokenKey);
  }

  // ---------- http core ----------
  static Future<dynamic> _send(String method, String path,
      {Object? body, Map<String, String>? form, bool auth = true, int seconds = 20}) async {
    // owner / manager sync runs on the separate server (port 8001)
    final base = path.startsWith('/sync/')
        ? Uri.parse(baseUrl).replace(port: 8001).toString()
        : baseUrl;
    final req = http.Request(method, Uri.parse('$base$path'));
    if (auth && token != null) req.headers['Authorization'] = 'Bearer $token';
    if (form != null) {
      req.bodyFields = form;
    } else if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    http.Response res;
    try {
      res = await http.Response.fromStream(
          await req.send().timeout(Duration(seconds: seconds)));
    } catch (_) {
      throw ApiException('Cannot reach the server. Check your connection.');
    }
    dynamic data;
    if (res.body.isNotEmpty) {
      try {
        data = jsonDecode(utf8.decode(res.bodyBytes));
      } catch (_) {}
    }
    if (res.statusCode >= 200 && res.statusCode < 300) return data;
    if (res.statusCode == 401 && auth) {
      await logout();
      onUnauthorized?.call();
      throw ApiException('Session expired. Please login again.', 401);
    }
    var msg = 'Something went wrong (${res.statusCode})';
    if (data is Map && data['detail'] != null) {
      final d = data['detail'];
      if (d is String) {
        msg = d;
      } else if (d is List && d.isNotEmpty && d.first is Map) {
        msg = (d.first['msg'] ?? msg).toString();
      }
    }
    throw ApiException(msg, res.statusCode);
  }

  static Future<void> notifyTechnicians(int id) async => _send('POST', '/push/job/$id');

  // ---------- GPS ----------
  static Future<void> sendMyLocation(double lat, double lng) async =>
      _send('POST', '/geo/me', body: {'lat': lat, 'lng': lng});

  static Future<void> sendBookingLocation(int id, double lat, double lng) async =>
      _send('POST', '/geo/bookings/$id', body: {'lat': lat, 'lng': lng});

  // ---------- AI triage (tier) ----------
  /// Null when this booking has not been analysed yet (404).
  static Future<Map<String, dynamic>?> workflow(int id) async {
    try {
      return Map<String, dynamic>.from(await _send('GET', '/ai/bookings/$id/workflow') as Map);
    } on ApiException catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }

  static Future<Map<String, dynamic>> triage(int id, String text) async =>
      Map<String, dynamic>.from(await _send('POST', '/ai/triage',
          body: {'booking_id': id, 'complaint_text': text}, seconds: 90) as Map);

  /// Creates the booking and runs AI from just an address and a description.
  static Future<Map<String, dynamic>> bookWithAI(String address, String issue) async =>
      Map<String, dynamic>.from(await _send('POST', '/ai/triage',
          body: {'address': address, 'complaint_text': issue}, seconds: 90) as Map);

  static Future<void> tenantApproval(int id, String decision) async =>
      _send('POST', '/ai/bookings/$id/tenant-approval', body: {'decision': decision});

  /// Links the booking to its property and tells the owner and manager.
  static Future<void> syncJob(int id) async => _send('POST', '/sync/jobs/$id');

  // ---------- bookings ----------
  static Booking _one(dynamic d) => Booking.fromJson(d as Map<String, dynamic>);

  static Future<List<Booking>> myBookings() async =>
      (await _send('GET', '/services/bookings') as List)
          .map((e) => Booking.fromJson(e as Map<String, dynamic>))
          .toList();

  static Future<Booking> getBooking(int id) async =>
      _one(await _send('GET', '/services/bookings/$id'));

  static Future<Booking> createBooking({
    required String serviceType,
    required String title,
    required String address,
    String? description,
    List<String> issues = const [],
    String priority = 'normal',
    DateTime? scheduledAt,
  }) async =>
      _one(await _send('POST', '/services/bookings', body: {
        'service_type': serviceType,
        'title': title,
        'address': address,
        'description': description,
        'issues': issues,
        'priority': priority,
        'scheduled_at': scheduledAt?.toUtc().toIso8601String(),
      }));

  static Future<Booking> cancel(int id, [String? reason]) async =>
      _one(await _send('POST', '/services/bookings/$id/cancel', body: {'reason': reason}));

  static Future<Booking> pay(int id, String method) async =>
      _one(await _send('POST', '/services/bookings/$id/pay', body: {'method': method}));

  static Future<Booking> rate(int id, int rating, String? review) async =>
      _one(await _send('POST', '/services/bookings/$id/rate',
          body: {'rating': rating, 'review': review}));

  static Future<Map<String, dynamic>> stats() async =>
      Map<String, dynamic>.from(await _send('GET', '/services/me/stats') as Map);
}