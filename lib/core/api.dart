// ignore_for_file: unnecessary_import

import 'dart:convert';
import 'dart:typed_data';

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

/// Override the server with:  flutter run --dart-define=API_URL=http://192.168.x.x:8000/api
class Api {
  static const _envUrl = String.fromEnvironment('API_URL');

  /// Used by release APKs built without --dart-define. Change to your PC's
  /// current Wi-Fi IP (ipconfig -> IPv4 Address).
  static const _lanUrl = 'http://192.168.29.126:8000/api';

  static String get baseUrl {
    if (_envUrl.isNotEmpty) return _envUrl;
    if (kIsWeb) return 'http://localhost:8000/api';
    return kReleaseMode ? _lanUrl : 'http://10.0.2.2:8000/api'; // 10.0.2.2 = Android emulator
  }

  static const _tokenKey = 'pv_pro_token';
  static const _proRole = 'service_provider'; // backend role for every professional
  static String? token;
  static Map<String, dynamic> user = {};
  static ProProfile? profile;
  static VoidCallback? onUnauthorized;

  /// Bump after any change so lists reload.
  static final ValueNotifier<int> refresh = ValueNotifier<int>(0);
  static void notify() => refresh.value++;

  static int? get myId => user['id'] as int?;
  static String get name {
    final p = profile?.name ?? '';
    if (p.trim().isNotEmpty) return p;
    for (final k in ['name', 'full_name']) {
      final v = user[k]?.toString().trim() ?? '';
      if (v.isNotEmpty) return v;
    }
    final e = user['email']?.toString() ?? '';
    return e.contains('@') ? e.split('@').first : 'Professional';
  }

  static String get firstName => name.split(' ').first;

  // ---------- session ----------
  static Future<bool> restore() async {
    final p = await SharedPreferences.getInstance();
    token = p.getString(_tokenKey);
    if (token == null) return false;
    try {
      await _loadMe();
      await loadProfile();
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
      r = await _send('POST', '/auth/login', body: {'email': email, 'password': password}, auth: false);
    } on ApiException catch (e) {
      if (e.status == 422 || e.status == 415 || e.status == 400) {
        r = await _send('POST', '/auth/login', form: {'username': email, 'password': password}, auth: false);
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
      user = (r is Map && r['user'] is Map) ? Map<String, dynamic>.from(r['user'] as Map) : {'email': email};
    }
    final role = (user['role'] ?? '').toString();
    if (role.isNotEmpty && role != _proRole) {
      await logout();
      throw ApiException('This is the Propverse Services app for service professionals. Customers please use the Propverse app.');
    }
    try {
      await loadProfile();
    } catch (_) {
      profile = null;
    }
  }

  /// Creates a professional account (role = service_provider) and logs in,
  /// so the signup form can save skills / documents with a valid token.
  static Future<void> register({
    required String name,
    required String phone,
    required String email,
    required String password,
  }) async {
    await _send('POST', '/services/technician/register', auth: false, body: {
      'name': name,
      'phone': phone,
      'email': email,
      'password': password,
    });
    await login(email, password);
  }

  static Future<void> logout() async {
    token = null;
    user = {};
    profile = null;
    final p = await SharedPreferences.getInstance();
    await p.remove(_tokenKey);
  }

  // ---------- http core ----------
  static Future<dynamic> _send(String method, String path,
      {Object? body, Map<String, String>? form, Uint8List? bytes, bool auth = true}) async {
    final req = http.Request(method, Uri.parse('$baseUrl$path'));
    if (auth && token != null) req.headers['Authorization'] = 'Bearer $token';
    if (form != null) {
      req.bodyFields = form;
    } else if (bytes != null) {
      req.headers['Content-Type'] = 'application/octet-stream';
      req.bodyBytes = bytes;
    } else if (body != null) {
      req.headers['Content-Type'] = 'application/json';
      req.body = jsonEncode(body);
    }
    http.Response res;
    try {
      res = await http.Response.fromStream(await req.send().timeout(const Duration(seconds: 30)));
    } catch (e) {
      // Shows the exact URL and reason while testing. Replace with a short
      // message before publishing the app.
      throw ApiException('Cannot reach $baseUrl\n$e');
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

  // ---------- professional profile ----------
  static Future<ProProfile> loadProfile() async {
    final p = ProProfile.fromJson(
        Map<String, dynamic>.from(await _send('GET', '/services/technician/me') as Map));
    profile = p;
    return p;
  }

  static Future<ProProfile> saveProfile({
    required List<String> skills,
    required Map<String, dynamic> skillDetails,
    required int experienceYears,
    required String serviceArea,
    String? bio,
    double? visitFee,
    String? upiId,
    bool available = true,
  }) async {
    final p = ProProfile.fromJson(Map<String, dynamic>.from(await _send('PUT', '/services/technician/me', body: {
      'skills': skills,
      'skill_details': skillDetails,
      'experience_years': experienceYears,
      'service_area': serviceArea,
      'bio': bio,
      'visit_fee': visitFee,
      'upi_id': upiId,
      'available': available,
    }) as Map));
    profile = p;
    notify();
    return p;
  }

  /// Change only the payout UPI id (re-sends the rest of the profile unchanged).
  static Future<ProProfile> saveUpi(String upi) {
    final p = profile!;
    return saveProfile(
      skills: p.skills,
      skillDetails: p.skillDetails,
      experienceYears: p.experienceYears,
      serviceArea: p.serviceArea,
      bio: p.bio,
      visitFee: p.visitFee,
      upiId: upi,
      available: p.available,
    );
  }

  static Future<ProProfile> setAvailable(bool v) async {
    final p = ProProfile.fromJson(Map<String, dynamic>.from(
        await _send('POST', '/services/technician/availability', body: {'available': v}) as Map));
    profile = p;
    notify();
    return p;
  }

  static Future<void> uploadDocument(String kind, Uint8List bytes, String filename) async {
    await _send('POST', '/services/technician/documents/$kind?filename=${Uri.encodeQueryComponent(filename)}',
        bytes: bytes);
    await loadProfile();
  }

  // ---------- jobs ----------
  static List<Booking> _list(dynamic d) =>
      (d as List).map((e) => Booking.fromJson(Map<String, dynamic>.from(e as Map))).toList();

  static Future<List<Booking>> availableJobs() async => _list(await _send('GET', '/services/jobs/available'));
  static Future<List<Booking>> myJobs() async => _list(await _send('GET', '/services/bookings'));

  static Future<Booking> getBooking(int id) async =>
      Booking.fromJson(Map<String, dynamic>.from(await _send('GET', '/services/bookings/$id') as Map));

  static Future<Booking> _action(int id, String action, [Object? body]) async => Booking.fromJson(
      Map<String, dynamic>.from(await _send('POST', '/services/bookings/$id/$action', body: body ?? {}) as Map));

  static Future<Booking> accept(int id) => _action(id, 'accept');
  static Future<void> decline(int id) async => _send('POST', '/services/bookings/$id/decline', body: {});
  static Future<Booking> release(int id) => _action(id, 'release');
  static Future<Booking> arrived(int id) => _action(id, 'arrived');
  static Future<Booking> start(int id) => _action(id, 'start');
  static Future<Booking> complete(int id, double price) => _action(id, 'complete', {'price': price});

  static Future<void> saveDeviceToken(String token) async =>
      _send('POST', '/push/token', body: {'token': token});

  // ---------- GPS ----------
  static Future<void> sendMyLocation(double lat, double lng) async =>
      _send('POST', '/geo/me', body: {'lat': lat, 'lng': lng});

  static Future<void> sendBookingLocation(int id, double lat, double lng) async =>
      _send('POST', '/geo/bookings/$id', body: {'lat': lat, 'lng': lng});

  // ---------- AI ----------
  /// Null when the job has no AI analysis (404).
  static Future<Map<String, dynamic>?> workflow(int id) async {
    try {
      return Map<String, dynamic>.from(await _send('GET', '/ai/bookings/$id/workflow') as Map);
    } on ApiException catch (e) {
      if (e.status == 404) return null;
      rethrow;
    }
  }


  static Future<void> respondOffer(int id, String decision) async =>
      _send('POST', '/ai/bookings/$id/offer/respond', body: {'decision': decision});

  // ---------- AI photo check ----------
  static Future<Map<String, dynamic>> photoStatus(int id) async =>
      Map<String, dynamic>.from(await _send('GET', '/photo-ai/jobs/$id') as Map);

  static Future<void> uploadWorkPhoto(int id, String role, Uint8List bytes) async =>
      _send('POST', '/photo-ai/jobs/$id/$role', bytes: bytes);

  static Future<void> analysePhotos(int id) async => _send('POST', '/photo-ai/jobs/$id/analyse');

  static Future<void> uploadRepairImage(int id, String role, Uint8List bytes, String name) async =>
      _send('POST',
          '/ai/bookings/$id/repair-images?role=$role&filename=${Uri.encodeQueryComponent(name)}',
          bytes: bytes);

  static Future<Earnings> earnings() async =>
      Earnings.fromJson(Map<String, dynamic>.from(await _send('GET', '/services/technician/earnings') as Map));
}