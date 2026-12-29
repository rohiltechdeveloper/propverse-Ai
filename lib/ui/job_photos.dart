import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;

import '../core/api.dart';
import '../theme.dart';
import 'ui_kit.dart';

/// Before / after photos + AI check for one job. Used by the job page and the Photos tab.
class JobPhotos extends StatefulWidget {
  final int id;
  const JobPhotos(this.id, {super.key});

  /// Saved photos downloaded from the backend, so scrolling does not fetch them again.
  static final _cache = <String, Uint8List>{};
  static void clearCache() => _cache.clear();

  @override
  State<JobPhotos> createState() => _JobPhotosState();
}

class _JobPhotosState extends State<JobPhotos> {
  Map<String, dynamic>? info;
  String? busy, error;
  bool analysing = false;

  int get id => widget.id;

  @override
  void initState() {
    super.initState();
    Api.refresh.addListener(_load);
    _load();
  }

  @override
  void dispose() {
    Api.refresh.removeListener(_load);
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final s = await Api.photoStatus(id);
      for (final role in ['before', 'after']) {
        final key = '$id-$role';
        if (s['has_$role'] != true || JobPhotos._cache.containsKey(key)) continue;
        final res = await http.get(Uri.parse('${Api.baseUrl}/photo-ai/jobs/$id/$role'),
            headers: {'Authorization': 'Bearer ${Api.token}'}).timeout(const Duration(seconds: 30));
        if (res.statusCode == 200) JobPhotos._cache[key] = res.bodyBytes;
      }
      if (mounted) setState(() { info = s; error = null; });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> _upload(String role) async {
    try {
      final f = await FilePicker.pickFile(
          type: FileType.custom, allowedExtensions: const ['jpg', 'jpeg', 'png', 'webp']);
      if (f == null) return;
      final bytes = await f.readAsBytes();
      if (!mounted) return;
      setState(() => busy = role);
      await Api.uploadWorkPhoto(id, role, bytes);
      JobPhotos._cache.remove('$id-$role');
      await _load();
      Api.notify(); // the other page showing this job reloads too
      if (mounted && info?['has_before'] == true && info?['has_after'] == true) await _analyse();
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => busy = null);
  }

  Future<void> _analyse() async {
    if (analysing || !mounted) return;
    setState(() => analysing = true);
    try {
      await Api.analysePhotos(id);
      await _load();
    } catch (e) {
      if (mounted) showSnack(context, e.toString());
    }
    if (mounted) setState(() => analysing = false);
  }

  void _view(Uint8List bytes) => showDialog(
        context: context,
        builder: (c) => GestureDetector(
          onTap: () => Navigator.pop(c),
          child: Dialog(
            insetPadding: const EdgeInsets.all(12),
            child: InteractiveViewer(child: Image.memory(bytes)),
          ),
        ),
      );

  Widget _slot(String role, String label) {
    final image = JobPhotos._cache['$id-$role'];
    return Expanded(
      child: Column(children: [
        InkWell(
          onTap: image != null ? () => _view(image) : (busy == null ? () => _upload(role) : null),
          child: Container(
            height: 120,
            width: double.infinity,
            clipBehavior: Clip.antiAlias,
            decoration: BoxDecoration(color: AppColors.lightGrey, borderRadius: BorderRadius.circular(16)),
            child: busy == role
                ? const Center(child: CircularProgressIndicator())
                : image != null
                    ? Image.memory(image, fit: BoxFit.cover, cacheWidth: 600)
                    : Column(mainAxisAlignment: MainAxisAlignment.center, children: [
                        const Icon(Icons.add_a_photo_outlined),
                        const SizedBox(height: 6),
                        Text('Upload $label'),
                      ]),
          ),
        ),
        const SizedBox(height: 4),
        if (image == null)
          Text(label, style: const TextStyle(fontSize: 12))
        else
          TextButton(
              onPressed: busy == null ? () => _upload(role) : null,
              child: Text('Change $label')),
      ]),
    );
  }

  Widget _result() {
    if (analysing) {
      return const Padding(
        padding: EdgeInsets.only(top: 12),
        child: Row(children: [
          SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)),
          SizedBox(width: 10),
          Text('AI is checking the photos...'),
        ]),
      );
    }
    if (info?['has_before'] != true || info?['has_after'] != true) return const SizedBox.shrink();
    final r = info?['result'] as Map?;
    final issues = (r?['remaining_issues'] as List?) ?? const [];
    final safety = r?['safety_concern']?.toString() ?? '';
    final done = {
          'yes': 'Work looks done',
          'partly': 'Work looks partly done',
          'no': 'Work does not look done',
        }[r?['work_done']] ??
        'Cannot tell from the photos';
    return Padding(
      padding: const EdgeInsets.only(top: 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (r != null) ...[
          Text(done, style: const TextStyle(fontWeight: FontWeight.w800)),
          const SizedBox(height: 4),
          Text('${r['summary']}'),
          if (r['same_area'] != true) const Text('The two photos may not show the same place.'),
          for (final i in issues) Text('• $i'),
          if (safety.isNotEmpty) Text('Safety: $safety'),
          const Text('AI opinion only. Check the work yourself.', style: TextStyle(fontSize: 12)),
        ],
        TextButton(onPressed: _analyse, child: Text(r == null ? 'Analyse with AI' : 'Analyse again')),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) => Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (error != null) Padding(padding: const EdgeInsets.only(bottom: 8), child: Text(error!)),
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          _slot('before', 'Before'),
          const SizedBox(width: 12),
          _slot('after', 'After'),
        ]),
        _result(),
      ]);
}