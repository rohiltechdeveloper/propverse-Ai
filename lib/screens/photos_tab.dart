import 'package:flutter/material.dart';

import '../core/api.dart';
import '../core/models.dart';
import '../ui/job_photos.dart';
import '../ui/ui_kit.dart';

/// Photo history of every job this technician has taken, newest first.
class PhotosTab extends StatefulWidget {
  const PhotosTab({super.key});
  @override
  State<PhotosTab> createState() => _PhotosTabState();
}

class _PhotosTabState extends State<PhotosTab> {
  List<Booking> jobs = [];
  String? error;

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
      final r = (await Api.myJobs()).where((j) => j.isActive || j.status == 'completed').toList()
        ..sort((a, b) => b.id.compareTo(a.id));
      if (mounted) setState(() { jobs = r; error = null; });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Photo history')),
      body: RefreshIndicator(
        onRefresh: () async {
          JobPhotos.clearCache();
          await _load();
          Api.notify();
        },
        child: ListView.builder(
          physics: const AlwaysScrollableScrollPhysics(),
          // bottom space keeps the last card above the floating tab bar
          padding: const EdgeInsets.fromLTRB(20, 20, 20, 120),
          itemCount: jobs.isEmpty ? 1 : jobs.length,
          itemBuilder: (context, i) {
            if (jobs.isEmpty) {
              return Text(error ?? 'No jobs yet. Accept a job to add photos.');
            }
            final j = jobs[i];
            return Padding(
              key: ValueKey(j.id),
              padding: const EdgeInsets.only(bottom: 12),
              child: AppCard(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(j.title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontWeight: FontWeight.w800)),
                  const SizedBox(height: 4),
                  Text('#${j.id}  •  ${fmtDate(j.createdAt)}  •  ${j.status.replaceAll('_', ' ')}',
                      style: const TextStyle(fontSize: 12)),
                  const SizedBox(height: 12),
                  JobPhotos(j.id),
                ]),
              ),
            );
          },
        ),
      ),
    );
  }
}