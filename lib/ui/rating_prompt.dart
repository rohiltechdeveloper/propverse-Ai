import 'dart:async';

import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../theme.dart';

/// Asks the tenant to rate the assigned technician once a job is completed.
/// Checks on open, on resume, after any change, and every 20 seconds.
class RatingWatcher extends StatefulWidget {
  final Widget child;
  const RatingWatcher({super.key, required this.child});

  @override
  State<RatingWatcher> createState() => _RatingWatcherState();
}

class _RatingWatcherState extends State<RatingWatcher> {
  final Set<int> _later = {}; // asked again the next time the app opens
  late final AppLifecycleListener _life;
  Timer? _timer;
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _life = AppLifecycleListener(onResume: _check);
    _timer = Timer.periodic(const Duration(seconds: 20), (_) => _check());
    Api.refresh.addListener(_check);
    WidgetsBinding.instance.addPostFrameCallback((_) => _check());
  }

  @override
  void dispose() {
    Api.refresh.removeListener(_check);
    _timer?.cancel();
    _life.dispose();
    super.dispose();
  }

  Future<void> _check() async {
    if (_busy || !mounted || Api.token == null) return;
    _busy = true;
    try {
      final pending = (await Api.myBookings())
          .where((b) => b.status == 'completed' && b.rating == null && b.technician != null)
          .toList();
      final fresh = pending.where((b) => !_later.contains(b.id)).toList();
      // Do not pop up over another screen or dialog.
      if (!mounted || fresh.isEmpty || !(ModalRoute.of(context)?.isCurrent ?? false)) return;

      final sent = await showModalBottomSheet<bool>(
        context: context,
        isScrollControlled: true,
        backgroundColor: AppColors.white,
        builder: (_) => _RatingSheet(fresh.first),
      );
      if (sent == true) {
        Api.notify();
      } else {
        _later.addAll(pending.map((b) => b.id));
      }
    } catch (_) {
      // Server not reachable: try again on the next check.
    } finally {
      _busy = false;
    }
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

class _RatingSheet extends StatefulWidget {
  final Booking booking;
  const _RatingSheet(this.booking);

  @override
  State<_RatingSheet> createState() => _RatingSheetState();
}

class _RatingSheetState extends State<_RatingSheet> {
  final _review = TextEditingController();
  int _stars = 0;
  bool _sending = false;
  String? _error;

  @override
  void dispose() {
    _review.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      final text = _review.text.trim();
      await Api.rate(widget.booking.id, _stars, text.isEmpty ? null : text);
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) {
        setState(() {
          _sending = false;
          _error = e.toString();
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final tech = widget.booking.technician?['name']?.toString() ?? 'your technician';
    return Padding(
      padding: EdgeInsets.fromLTRB(20, 20, 20, 20 + MediaQuery.viewInsetsOf(context).bottom),
      child: SingleChildScrollView(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text('How was $tech\'s service?',
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
          const SizedBox(height: 4),
          Text(widget.booking.title,
              textAlign: TextAlign.center, style: const TextStyle(color: AppColors.grey)),
          const SizedBox(height: 12),
          Row(mainAxisAlignment: MainAxisAlignment.center, children: [
            for (var i = 1; i <= 5; i++)
              IconButton(
                onPressed: _sending ? null : () => setState(() => _stars = i),
                icon: Icon(i <= _stars ? Icons.star_rounded : Icons.star_outline_rounded, size: 34),
              ),
          ]),
          TextField(
            controller: _review,
            maxLines: 3,
            decoration: const InputDecoration(hintText: 'Write a review (optional)'),
          ),
          if (_error != null)
            Padding(padding: const EdgeInsets.only(top: 8), child: Text(_error!)),
          const SizedBox(height: 14),
          SizedBox(
            width: double.infinity,
            child: FilledButton(
              onPressed: _stars == 0 || _sending ? null : _submit,
              child: Text(_sending ? 'Sending...' : 'Submit'),
            ),
          ),
          TextButton(
            onPressed: _sending ? null : () => Navigator.pop(context, false),
            child: const Text('Later'),
          ),
        ]),
      ),
    );
  }
} 