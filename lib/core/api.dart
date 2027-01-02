import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

class Api {
  static const _env = String.fromEnvironment('API_URL');
  static String get baseUrl => _env.isNotEmpty ? _env : 'http://localhost:8000/api';
  static String? token;
  static Map<String, dynamic> user = {};

  static Future<dynamic> _call(String path, [Map? body]) async {
    final uri = Uri.parse('$baseUrl$path');
    final headers = {
      'Content-Type': 'application/json',
      if (token != null) 'Authorization': 'Bearer $token',
    };
    final r = body == null
        ? await http.get(uri, headers: headers)
        : await http.post(uri, headers: headers, body: jsonEncode(body));
    final data = jsonDecode(utf8.decode(r.bodyBytes));
    if (r.statusCode >= 300) {
      final d = data is Map ? data['detail'] : null;
      throw d is String ? d : 'Check your details (${r.statusCode})';
    }
    return data;
  }

  static Future<dynamic> get(String path) => _call(path);

  static Future<void> _me() async {
    final m = await _call('/auth/me') as Map;
    user = Map<String, dynamic>.from(m['user'] is Map ? m['user'] as Map : m);
    if (user['role'] != 'broker') {
      await logout();
      throw 'This app is only for brokers';
    }
  }

  static Future<bool> restore() async {
    token = (await SharedPreferences.getInstance()).getString('broker_token');
    if (token == null) return false;
    try {
      await _me();
      return true;
    } catch (_) {
      token = null;
      return false;
    }
  }

  static Future<void> login(String email, String password) async {
    token = null;
    final r = await _call('/auth/login', {'email': email, 'password': password}) as Map;
    token = (r['access_token'] ?? r['token']) as String;
    await _me();
    await (await SharedPreferences.getInstance()).setString('broker_token', token!);
  }

  static Future<void> register(String name, String phone, String email, String password) =>
      _call('/v1/broker-signup',
          {'name': name, 'phone': phone, 'email': email, 'password': password});

  static Future<void> logout() async {
    token = null;
    user = {};
    await (await SharedPreferences.getInstance()).remove('broker_token');
  }
}
