import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:image_picker/image_picker.dart';
import 'package:url_launcher/url_launcher.dart';

import '../core/api.dart';
import '../header.dart';

Map<String, String> get _auth => {'Authorization': 'Bearer ${Api.token}'};
String get _v1 => '${Api.baseUrl}/v1';
const _types = ['House', 'Studio', 'Commercial', 'Shop', 'Hospital', 'School', 'College', 'Empty land'];
const _n = ['1', '2', '3', '4', '5+'];
const _items = ['Bed', 'Sofa', 'Fridge', 'Oven', 'Washing machine', 'Dryer', 'AC'];
const _school = <String, List<String>?>{'Built-up sq ft': null, 'Construction year': null, 'Students': null, 'Staff': null};
// null = number input, otherwise tap options; a '+' key allows many
const _fields = <String, Map<String, List<String>?>>{
  'House': {'Built-up sq ft': null, 'Floors': ['Ground', 'G+1', 'G+2', 'G+3'], 'Bedrooms': _n,
    'Bathrooms': _n, 'Kitchens': _n, 'Parking': ['None', 'Garage', 'Car park'], 'Items+': _items},
  'Studio': {'Floor': ['Ground', '1', '2', '3', '4+'], 'Items+': _items},
  'Commercial': {'Built-up sq ft': null, 'Suitable for+': ['Office', 'Restaurant', 'Warehouse', 'Clinic']},
  'Shop': {'Floor': ['Ground', '1', '2+'], 'Suitable for+': ['Retail', 'Restaurant', 'Salon', 'Pharmacy']},
  'Hospital': {'Built-up sq ft': null, 'Patients': null, 'Doctors': null, 'Operating doctors': null,
    'Nurses': null, 'Technicians': null},
  'School': _school,
  'College': _school,
  'Empty land': {'Road width ft': null, 'Facing': ['North', 'South', 'East', 'West'], 'Corner plot': ['Yes', 'No']},
};
const _areas = ['Dubai Marina', 'Downtown', 'Deira', 'Bur Dubai', 'JVC', 'Sharjah', 'Fujairah', 'Other'];

String _price(Map p) => p['price'] == null
    ? 'Contact for price'
    : '${p['currency']} ${(p['price'] as num).toStringAsFixed(0)}${p['negotiable'] == true ? ' (Negotiable)' : ''}';

class MarketplaceScreen extends StatefulWidget {
  const MarketplaceScreen({super.key, this.onlyMine = false});
  final bool onlyMine;
  @override
  State<MarketplaceScreen> createState() => _MarketState();
}

class _MarketState extends State<MarketplaceScreen> {
  String category = '';
  late Future<List> items = _load();

  Future<List> _load() async {
    final r = await http.get(Uri.parse('$_v1/user-listings?category=$category'), headers: _auth);
    if (r.statusCode != 200) throw Exception('Could not load (${r.statusCode})');
    final all = jsonDecode(utf8.decode(r.bodyBytes)) as List;
    return widget.onlyMine ? all.where((p) => p['is_mine'] == true).toList() : all;
  }

  void _reload() => setState(() {
        items = _load();
      });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      floatingActionButton: FloatingActionButton.extended(
        icon: const Icon(Icons.add),
        label: const Text('Post property'),
        onPressed: () async {
          await Navigator.push(
              context, MaterialPageRoute(builder: (_) => const PostPropertyScreen()));
          if (mounted) _reload();
        },
      ),
      body: Column(children: [
        DarkHeader(widget.onlyMine ? 'My listings' : 'Explore',
            widget.onlyMine ? 'Your properties and leads' : 'All properties',
            icon: widget.onlyMine ? Icons.home_work : Icons.search),
        const SizedBox(height: 12),
        Wrap(spacing: 8, children: [
          for (final c in ['', 'residential', 'commercial'])
            ChoiceChip(
              label: Text(c.isEmpty ? 'All' : c),
              selected: category == c,
              onSelected: (_) {
                category = c;
                _reload();
              },
            ),
        ]),
        Expanded(
          child: FutureBuilder<List>(
            future: items,
            builder: (context, s) {
              if (s.connectionState != ConnectionState.done) {
                return const Center(child: CircularProgressIndicator());
              }
              if (s.hasError) {
                return Center(child: TextButton(onPressed: _reload, child: Text('${s.error}. Retry')));
              }
              if (s.data!.isEmpty) return const Center(child: Text('No properties yet'));
              return ListView(
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 90),
                children: [
                  for (final p in s.data!)
                    Card(
                      clipBehavior: Clip.antiAlias,
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        if ((p['photos'] as List).isNotEmpty)
                          SizedBox(
                            height: 180,
                            child: PageView(children: [
                              for (final id in p['photos'])
                                Image.network('$_v1/listing-photos/$id',
                                    fit: BoxFit.cover,
                                    errorBuilder: (_, __, ___) =>
                                        const Center(child: Icon(Icons.broken_image))),
                            ]),
                          ),
                        ListTile(
                          onTap: () => Navigator.push(context,
                              MaterialPageRoute(builder: (_) => ListingDetail(p as Map))),
                          title: Text('${p['title']}'),
                          subtitle: Text(
                              '${p['category']} · ${p['property_type']} · ${p['area']}\n${p['posted_as'] == 'broker' ? 'Broker listing' : 'Owner listing'}'),
                          trailing: Text(
                              '${_price(p as Map)}\n${p['purpose']}',
                              textAlign: TextAlign.end),
                        ),
                      ]),
                    ),
                ],
              );
            },
          ),
        ),
      ]),
    );
  }
}

class PostPropertyScreen extends StatefulWidget {
  const PostPropertyScreen({super.key});
  @override
  State<PostPropertyScreen> createState() => _PostState();
}

class _PostState extends State<PostPropertyScreen> {
  final form = GlobalKey<FormState>();
  final fields = {
    for (final k in ['title', 'address', 'price', 'license', 'previous', 'description'])
      k: TextEditingController()
  };
  String type = 'House', purpose = 'sell', area = 'Dubai Marina', postedAs = 'broker';
  bool negotiable = false, showPrice = true;
  final details = <String, dynamic>{};
  final numbers = <String, TextEditingController>{};
  List<XFile> photos = [], identity = [], papers = [];
  bool busy = false;
  int? id; // set once saved, so a retry does not post twice
  int sent = 0;

  void _msg(String m) =>
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

  Future<void> _submit() async {
    if (id == null && !form.currentState!.validate()) return;
    if (photos.length < 4 || identity.isEmpty) return _msg('Add 4 photos and 1 identity proof');
    setState(() => busy = true);
    try {
      String v(String k) => fields[k]!.text.trim();
      if (id == null) {
        final keys = ['Total sq ft', ..._fields[type]!.keys];
        final all = <String, dynamic>{};
        for (final k in keys) {
          final value = numbers[k]?.text.trim() ?? details[k];
          if (value != null && value != '') all[k] = value;
        }
        if (v('previous').isNotEmpty) all['Previous owners'] = v('previous');
        final r = await http.post(Uri.parse('$_v1/user-listings'),
            headers: {..._auth, 'Content-Type': 'application/json'},
            body: jsonEncode({
              'category': type == 'House' || type == 'Studio' ? 'residential' : 'commercial',
              'property_type': type,
              'purpose': purpose == 'sell' ? 'sale' : purpose,
              'title': v('title'), 'area': area, 'address': v('address'),
              'price': double.tryParse(v('price')), 'negotiable': negotiable,
              'show_price': showPrice, 'posted_as': postedAs, 'license_no': v('license'),
              'description': v('description'), 'details': all,
            }));
        if (r.statusCode != 201) throw Exception('Could not post: ${r.body}');
        id = jsonDecode(r.body)['id'] as int;
      }
      final files = [
        for (final f in photos) ('photos', f),
        for (final f in identity) ('docs?kind=identity', f),
        for (final f in papers) ('docs?kind=property', f),
      ];
      while (sent < files.length) {
        final r = await http.post(Uri.parse('$_v1/user-listings/$id/${files[sent].$1}'),
            headers: _auth, body: await files[sent].$2.readAsBytes());
        if (r.statusCode != 201) throw Exception('Upload failed: ${r.body}');
        sent++;
      }
      final done = await http.post(Uri.parse('$_v1/user-listings/$id/publish'), headers: _auth);
      if (done.statusCode != 200) throw Exception(done.body);
      if (mounted) Navigator.pop(context);
    } catch (e) {
      if (mounted) {
        _msg('$e');
        setState(() => busy = false);
      }
    }
  }

  Widget _head(String text) => Padding(
        padding: const EdgeInsets.only(top: 24),
        child: Text(text, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w800)),
      );

  Widget _field(String key, String label, {bool number = false, bool required = true}) => Padding(
        padding: const EdgeInsets.only(top: 12),
        child: TextFormField(
          controller: fields[key],
          keyboardType: number ? TextInputType.number : TextInputType.text,
          maxLines: key == 'description' ? 3 : 1,
          decoration: InputDecoration(labelText: label, border: const OutlineInputBorder()),
          validator: (v) {
            final t = (v ?? '').trim();
            if (required && t.length < (number ? 1 : 2)) return 'Enter $label';
            if (number && t.isNotEmpty && double.tryParse(t) == null) return 'Numbers only';
            return null;
          },
        ),
      );

  Widget _pick(String label, String value, List<String> options, ValueChanged<String> set) => Padding(
        padding: const EdgeInsets.only(top: 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(label, style: const TextStyle(fontWeight: FontWeight.w700)),
          const SizedBox(height: 6),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final o in options)
              ChoiceChip(label: Text(o), selected: value == o, onSelected: (_) => setState(() => set(o))),
          ]),
        ]),
      );

  final _bytes = <String, Future<Uint8List>>{};

  Widget _upload(String label, List<XFile> files, int max, ValueChanged<List<XFile>> set) => Padding(
        padding: const EdgeInsets.only(top: 12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          OutlinedButton.icon(
            icon: const Icon(Icons.add_a_photo),
            label: Text('$label (${files.length}/$max)'),
            // locked once posting starts, so a retry sends the same files
            onPressed: busy || id != null || files.length >= max
                ? null
                : () async {
                    final p = await ImagePicker().pickMultiImage(maxWidth: 1600, imageQuality: 75);
                    if (mounted && p.isNotEmpty) {
                      setState(() => set([...files, ...p].take(max).toList()));
                    }
                  },
          ),
          if (files.isNotEmpty) const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final f in files)
              Stack(children: [
                ClipRRect(
                  borderRadius: BorderRadius.circular(12),
                  child: SizedBox(
                    width: 96,
                    height: 96,
                    child: FutureBuilder<Uint8List>(
                      future: _bytes.putIfAbsent(f.path, f.readAsBytes),
                      builder: (_, snap) => snap.hasData
                          ? Image.memory(snap.data!, fit: BoxFit.cover)
                          : const Center(child: CircularProgressIndicator()),
                    ),
                  ),
                ),
                if (!busy && id == null)
                  Positioned(
                    top: 4,
                    right: 4,
                    child: GestureDetector(
                      onTap: () => setState(() => set(files.where((x) => x != f).toList())),
                      child: const CircleAvatar(
                          radius: 12,
                          backgroundColor: Colors.black,
                          child: Icon(Icons.close, size: 16, color: Colors.white)),
                    ),
                  ),
              ]),
          ]),
        ]),
      );

  Widget _detail(String key, List<String>? options) {
    final label = key.replaceAll('+', '');
    if (options == null) {
      return Padding(
        padding: const EdgeInsets.only(top: 12),
        child: TextField(
            controller: numbers.putIfAbsent(key, TextEditingController.new),
            keyboardType: TextInputType.number,
            decoration: InputDecoration(labelText: label, border: const OutlineInputBorder())),
      );
    }
    final multi = key.endsWith('+');
    final picked = multi ? List<String>.from(details[key] ?? []) : <String>[];
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label),
        Wrap(spacing: 8, children: [
          for (final o in options)
            ChoiceChip(
              label: Text(o),
              selected: multi ? picked.contains(o) : details[key] == o,
              onSelected: (on) => setState(() {
                if (multi) {
                  details[key] = on ? [...picked, o] : picked.where((x) => x != o).toList();
                } else {
                  details[key] = o;
                }
              }),
            ),
        ]),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: const Text('Post property')),
      body: Form(
        key: form,
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            _head('1. What are you posting?'),
            _field('license', 'Broker licence number'),
            _pick('I want to', purpose, ['sell', 'rent', 'lease'], (o) => purpose = o),
            _pick('Property', type, _types, (o) => type = o),
            _pick('Area', area, _areas, (o) => area = o),
            _head('2. Property details'),
            _field('title', 'Title'),
            _field('address', 'Address / building name'),
            _detail('Total sq ft', null),
            for (final e in _fields[type]!.entries) _detail(e.key, e.value),
            _head('3. Price'),
            _field('price', 'Price (AED)', number: true),
            SwitchListTile(title: const Text('Negotiable'), value: negotiable,
                onChanged: (x) => setState(() => negotiable = x)),
            SwitchListTile(title: const Text('Show price to buyers'), value: showPrice,
                onChanged: (x) => setState(() => showPrice = x)),
            _field('previous', 'Previous owners', required: false),
            _field('description', 'Description', required: false),
            _head('4. Photos and proof'),
            _upload('Photos, min 4', photos, 5, (x) => photos = x),
            _upload('Identity proof (private)', identity, 3, (x) => identity = x),
            _upload('EC / legal papers (buyers see)', papers, 3, (x) => papers = x),
            const SizedBox(height: 12),
            FilledButton(
                onPressed: busy ? null : _submit,
                child: Text(busy ? 'Posting...' : 'Post property')),
          ]),
        ),
      ),
    );
  }
}

class ListingDetail extends StatelessWidget {
  const ListingDetail(this.p, {super.key});
  final Map p;
  String get _base => '$_v1/user-listings/${p['id']}';

  Future<void> _interest(BuildContext context, String message) async {
    final r = await http.post(Uri.parse('$_base/interest'),
        headers: {..._auth, 'Content-Type': 'application/json'},
        body: jsonEncode({'message': message}));
    if (!context.mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text(r.statusCode == 201 ? 'Sent to the poster' : 'Failed (${r.statusCode})')));
  }

  Future<void> _message(BuildContext context) async {
    final c = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (d) => AlertDialog(
        title: const Text('Message'),
        content: TextField(controller: c, maxLines: 3),
        actions: [TextButton(onPressed: () => Navigator.pop(d, true), child: const Text('Send'))],
      ),
    );
    if (ok == true && c.text.trim().length > 1 && context.mounted) {
      await _interest(context, c.text.trim());
    }
  }

  Future<void> _call() async {
    final r = await http.get(Uri.parse('$_base/contact'), headers: _auth);
    if (r.statusCode == 200) {
      await launchUrl(Uri(scheme: 'tel', path: '${jsonDecode(r.body)['phone']}'));
    }
  }

  Future<List> _interests() async {
    final r = await http.get(Uri.parse('$_base/interests'), headers: _auth);
    return r.statusCode == 200 ? jsonDecode(r.body) as List : [];
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text('${p['title']}')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        for (final i in p['photos'])
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(18),
              child: Image.network('$_v1/listing-photos/$i',
                  height: 240,
                  width: double.infinity,
                  fit: BoxFit.cover,
                  errorBuilder: (_, __, ___) => const SizedBox(
                      height: 120, child: Center(child: Icon(Icons.broken_image)))),
            ),
          ),
        ListTile(
          title: Text(_price(p)),
          subtitle: Text('${p['property_type']} for ${p['purpose']} · ${p['address']}, ${p['area']}\n'
              '${p['posted_as'] == 'broker' ? 'Broker, licence ${p['license_no']}' : 'Owner'}'),
        ),
        for (final e in ((p['details'] ?? {}) as Map).entries)
          ListTile(
            dense: true,
            title: Text('${e.key}'.replaceAll('+', '')),
            trailing: Text(e.value is List ? (e.value as List).join(', ') : '${e.value}'),
          ),
        if (p['description'] != null) Text('${p['description']}'),
        for (final d in p['docs']) Image.network('$_v1/listing-docs/$d', headers: _auth),
        if (p['is_mine'] == true)
          FutureBuilder<List>(
            future: _interests(),
            builder: (_, s) => Column(children: [
              const Text('Interested people'),
              for (final u in s.data ?? [])
                ListTile(title: Text('${u['name']} · ${u['phone']}'), subtitle: Text('${u['message']}')),
            ]),
          )
        else
          Wrap(spacing: 8, children: [
            FilledButton(onPressed: () => _interest(context, 'Added to cart'), child: const Text('Add to cart')),
            OutlinedButton(onPressed: _call, child: const Text('Call')),
            OutlinedButton(onPressed: () => _message(context), child: const Text('Message')),
          ]),
      ]),
    );
  }
}
