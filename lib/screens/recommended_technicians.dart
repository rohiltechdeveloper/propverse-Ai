import 'package:flutter/material.dart';

import '../core/api.dart';
import '../ui/ui_kit.dart';

class RecommendedTechnicians extends StatefulWidget {
  const RecommendedTechnicians(this.bookingId, {super.key});
  final int bookingId;

  @override
  State<RecommendedTechnicians> createState() => _State();
}

class _State extends State<RecommendedTechnicians> {
  late Future<List<Map<String, dynamic>>> _future = _load();

  Future<List<Map<String, dynamic>>> _load() =>
      Api.recommendedTechnicians(widget.bookingId);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(top: 16),
      child: AppCard(
        child: FutureBuilder<List<Map<String, dynamic>>>(
          future: _future,
          builder: (context, snap) {
            if (snap.connectionState != ConnectionState.done) {
              return const Center(child: CircularProgressIndicator());
            }
            if (snap.hasError) {
              return TextButton(
                onPressed: () => setState(() {
                  _future = _load();
                }),
                child: Text('${snap.error}\nTap to retry'),
              );
            }
            final list = snap.data!;
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text('AI Recommended Technicians',
                    style: TextStyle(fontWeight: FontWeight.bold)),
                if (list.isEmpty) const Text('No technicians found'),
                for (final t in list)
                  ListTile(
                    contentPadding: EdgeInsets.zero,
                    title: Text('${t['name']}'),
                    subtitle: Text(
                        '${t['is_rated'] == true ? '★ ${t['rating']}' : 'New'} · ${t['reason']}'),
                    trailing: _status('${t['availability']}'),
                  ),
              ],
            );
          },
        ),
      ),
    );
  }

  Widget _status(String s) {
    final color = switch (s) {
      'available' => Colors.green,
      'busy' => Colors.orange,
      'on_call' => Colors.blue,
      _ => Colors.grey,
    };
    return Text(s.replaceAll('_', ' ').toUpperCase(),
        style: TextStyle(color: color, fontWeight: FontWeight.bold, fontSize: 12));
  }
}
