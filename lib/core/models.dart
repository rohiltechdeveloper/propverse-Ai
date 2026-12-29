import 'package:flutter/material.dart';

/// One kind of house work. Everything a professional picks while registering
/// (issues they fix, tools they carry, licence) comes from here.
class ServiceInfo {
  final String key; // same keys as the backend
  final String label; // what the customer books
  final String worker; // who does it
  final IconData icon;
  final String blurb;
  final List<String> issues;
  final List<String> tools;
  final String? licenceLabel;
  const ServiceInfo(this.key, this.label, this.worker, this.icon, this.blurb,
      {required this.issues, required this.tools, this.licenceLabel});
}

const serviceCatalog = <ServiceInfo>[
  ServiceInfo('plumbing', 'Plumbing', 'Plumber', Icons.plumbing, 'Leaks, taps, pipes',
      issues: ['Leaking tap', 'Pipe leakage', 'Blocked drain', 'Toilet / flush problem', 'Water tank & motor', 'Bathroom fitting', 'Low water pressure', 'Geyser installation'],
      tools: ['Pipe wrench', 'Drain snake', 'Pipe cutter', 'Teflon tape & fittings', 'Drill machine']),
  ServiceInfo('electrical', 'Electrical', 'Electrician', Icons.electrical_services, 'Wiring, switches, fans',
      issues: ['Fan not working', 'Light / switch repair', 'MCB / fuse tripping', 'Wiring & short circuit', 'Inverter / UPS', 'New point installation', 'Doorbell / intercom', 'Meter board work'],
      tools: ['Multimeter', 'Tester & screwdrivers', 'Wire stripper', 'Drill machine', 'Ladder'],
      licenceLabel: 'Electrician licence no. (if any)'),
  ServiceInfo('ac_repair', 'AC Repair', 'AC Technician', Icons.ac_unit, 'Service, gas, installation',
      issues: ['AC not cooling', 'AC service / cleaning', 'Gas refilling', 'AC installation', 'Water leakage', 'Strange noise', 'Remote / PCB problem'],
      tools: ['Gas gauge', 'Vacuum pump', 'Multimeter', 'Pressure jet washer', 'Tool kit']),
  ServiceInfo('appliance_repair', 'Fridge & Washing Machine', 'Appliance Technician', Icons.local_laundry_service, 'Fridge, washing machine, TV',
      issues: ['Fridge not cooling', 'Fridge water leakage', 'Washing machine not draining', 'Washing machine not spinning', 'Washing machine noise', 'Microwave / oven repair', 'TV repair', 'RO water purifier service', 'Chimney / geyser repair'],
      tools: ['Multimeter', 'Tool kit', 'Gas charging kit', 'Spare parts kit']),
  ServiceInfo('cleaning', 'Home Cleaning', 'Cleaner', Icons.cleaning_services, 'Deep & regular cleaning',
      issues: ['Full home deep cleaning', 'Kitchen cleaning', 'Bathroom cleaning', 'Sofa & carpet cleaning', 'Water tank cleaning', 'Window / glass cleaning', 'Move-in / move-out cleaning'],
      tools: ['Vacuum cleaner', 'Scrubbing machine', 'Steam cleaner', 'Cleaning chemicals', 'Ladder']),
  ServiceInfo('painting', 'Painting', 'Painter', Icons.format_paint, 'Interior & exterior',
      issues: ['Interior painting', 'Exterior painting', 'Wall putty', 'Waterproofing', 'Damp / seepage', 'Texture & design', 'Wood polish', 'Touch-up work'],
      tools: ['Rollers & brushes', 'Spray gun', 'Ladder', 'Putty tools', 'Sander']),
  ServiceInfo('carpentry', 'Carpentry', 'Carpenter', Icons.carpenter, 'Doors, furniture, repairs',
      issues: ['Door repair', 'Window repair', 'Furniture repair', 'Lock & hinge fixing', 'Modular kitchen', 'Wardrobe work', 'Bed / table assembly', 'Wood polish'],
      tools: ['Drill machine', 'Saw set', 'Hammer & chisels', 'Measuring tools', 'Sander']),
  ServiceInfo('pest_control', 'Pest Control', 'Pest Controller', Icons.pest_control, 'Termites, cockroaches',
      issues: ['Cockroaches', 'Termites', 'Bed bugs', 'Mosquitoes', 'Rodents', 'Ants', 'General pest control'],
      tools: ['Spray machine', 'Gel treatment kit', 'Fogging machine', 'Protective gear'],
      licenceLabel: 'Pest control licence no. (if any)'),
  ServiceInfo('acting_driver', 'Acting Driver', 'Driver', Icons.drive_eta, 'Driver for your own car',
      issues: ['Hourly driver', 'Outstation trip', 'One-way drop', 'Night drive / after party', 'Airport pickup & drop', 'Daily commute'],
      tools: ['Own smartphone with GPS', 'Own two-wheeler to return'],
      licenceLabel: 'Driving licence no.'),
  ServiceInfo('handyman', 'General Technician', 'Handyman', Icons.handyman, 'All small home repairs',
      issues: ['Curtain rod / blinds fitting', 'TV wall mounting', 'Furniture assembly', 'Drilling & hanging', 'Lock repair', 'Door bell fitting', 'Small repairs'],
      tools: ['Drill machine', 'Tool kit', 'Ladder', 'Measuring tools']),
];

ServiceInfo serviceByKey(String key) =>
    serviceCatalog.firstWhere((s) => s.key == key, orElse: () => serviceCatalog.first);

class Booking {
  final int id;
  final String serviceType, title, priority, status, paymentStatus;
  final String? description, address, area, paymentMethod, review, cancelReason;
  final List<String> issues;
  final DateTime? scheduledAt, createdAt, arrivedAt, completedAt;
  final double? price;
  final int? rating;
  final Map<String, dynamic>? customer;

  Booking({
    required this.id,
    required this.serviceType,
    required this.title,
    required this.priority,
    required this.status,
    required this.paymentStatus,
    this.description,
    this.address,
    this.area,
    this.paymentMethod,
    this.review,
    this.cancelReason,
    this.issues = const [],
    this.scheduledAt,
    this.createdAt,
    this.arrivedAt,
    this.completedAt,
    this.price,
    this.rating,
    this.customer,
  });

  factory Booking.fromJson(Map<String, dynamic> j) => Booking(
        id: j['id'] as int,
        serviceType: j['service_type'] as String,
        title: j['title'] as String,
        priority: (j['priority'] ?? 'normal') as String,
        status: j['status'] as String,
        paymentStatus: (j['payment_status'] ?? 'unpaid') as String,
        description: j['description'] as String?,
        address: j['address'] as String?,
        area: j['area'] as String?,
        paymentMethod: j['payment_method'] as String?,
        review: j['review'] as String?,
        cancelReason: j['cancel_reason'] as String?,
        issues: ((j['issues'] ?? []) as List).map((e) => e.toString()).toList(),
        scheduledAt: _dt(j['scheduled_at']),
        createdAt: _dt(j['created_at']),
        arrivedAt: _dt(j['arrived_at']),
        completedAt: _dt(j['completed_at']),
        price: j['price'] == null ? null : double.tryParse(j['price'].toString()),
        rating: j['rating'] as int?,
        customer: j['customer'] as Map<String, dynamic>?,
      );

  static DateTime? _dt(dynamic v) => v == null ? null : DateTime.tryParse(v.toString())?.toLocal();

  bool get isPaid => paymentStatus == 'paid';
  bool get isActive => status == 'accepted' || status == 'in_progress';
}

class ProProfile {
  final bool complete, available, requireDocuments;
  final List<String> skills, documents;
  final Map<String, dynamic> skillDetails;
  final int experienceYears;
  final String serviceArea, verificationStatus, name;
  final String? bio, phone, email, upiId;
  final double? visitFee;

  ProProfile({
    required this.complete,
    required this.available,
    required this.requireDocuments,
    required this.skills,
    required this.documents,
    required this.skillDetails,
    required this.experienceYears,
    required this.serviceArea,
    required this.verificationStatus,
    required this.name,
    this.bio,
    this.phone,
    this.email,
    this.upiId,
    this.visitFee,
  });

  factory ProProfile.fromJson(Map<String, dynamic> j) => ProProfile(
        complete: j['complete'] == true,
        available: j['available'] == true,
        requireDocuments: j['require_documents'] == true,
        skills: ((j['skills'] ?? []) as List).map((e) => e.toString()).toList(),
        documents: ((j['documents'] ?? []) as List).map((e) => e.toString()).toList(),
        skillDetails: Map<String, dynamic>.from((j['skill_details'] ?? {}) as Map),
        experienceYears: (j['experience_years'] ?? 0) as int,
        serviceArea: (j['service_area'] ?? '').toString(),
        verificationStatus: (j['verification_status'] ?? 'pending').toString(),
        name: (j['name'] ?? '').toString(),
        bio: j['bio'] as String?,
        phone: j['phone'] as String?,
        email: j['email'] as String?,
        upiId: j['upi_id'] as String?,
        visitFee: j['visit_fee'] == null ? null : double.tryParse(j['visit_fee'].toString()),
      );

  bool get approved => verificationStatus == 'approved';

  List<String> listFor(String skill, String key) {
    final d = skillDetails[skill];
    if (d is Map && d[key] is List) return (d[key] as List).map((e) => e.toString()).toList();
    return [];
  }

  String licenceFor(String skill) {
    final d = skillDetails[skill];
    return d is Map ? (d['licence'] ?? '').toString() : '';
  }
}

class Earnings {
  final Map<String, dynamic> today, week, month;
  final int completedTotal, ratingCount;
  final double unpaid;
  final double? avgRating;
  final int? acceptanceRate;
  final String? upiId;
  final List<Map<String, dynamic>> history;

  Earnings.fromJson(Map<String, dynamic> j)
      : today = Map<String, dynamic>.from(j['today'] as Map),
        week = Map<String, dynamic>.from(j['week'] as Map),
        month = Map<String, dynamic>.from(j['month'] as Map),
        completedTotal = (j['completed_total'] ?? 0) as int,
        ratingCount = (j['rating_count'] ?? 0) as int,
        unpaid = ((j['unpaid'] ?? 0) as num).toDouble(),
        avgRating = j['avg_rating'] == null ? null : (j['avg_rating'] as num).toDouble(),
        acceptanceRate = j['acceptance_rate'] == null ? null : (j['acceptance_rate'] as num).round(),
        upiId = j['upi_id'] as String?,
        history = ((j['history'] ?? []) as List).map((e) => Map<String, dynamic>.from(e as Map)).toList();
}
