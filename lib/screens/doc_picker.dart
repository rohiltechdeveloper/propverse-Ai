import 'package:file_picker/file_picker.dart';

import '../core/api.dart';

/// Lets the professional choose a photo / PDF and uploads it. Returns an error text, or null if OK.
Future<String?> pickAndUploadDocument(String kind) async {
  try {
    final f = await FilePicker.pickFile(
      type: FileType.custom,
      allowedExtensions: const ['jpg', 'jpeg', 'png', 'webp', 'pdf'],
    );
    if (f == null) return 'cancelled';
    final bytes = await f.readAsBytes();
    await Api.uploadDocument(kind, bytes, f.name);
    return null;
  } catch (e) {
    return e.toString();
  }
}

const documentKinds = <List<String>>[
  ['photo', 'Your photo', 'A clear face photo'],
  ['id_proof', 'ID proof', 'Aadhaar, Voter ID or Driving licence'],
  ['certificate', 'Skill certificate (optional)', 'ITI / training / experience letter'],
];