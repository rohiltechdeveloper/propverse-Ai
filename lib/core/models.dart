import 'package:flutter/material.dart';

/// Everything a customer can book. Keys match the backend and the Propverse Pro app.
class ServiceInfo {
  final String key;
  final String label;
  final IconData icon;
  final String blurb;
  final List<String> issues; // common problems the customer can tick
  final String addressLabel;
  final String addressHint;
  final String descHint;
  const ServiceInfo(
    this.key,
    this.label,
    this.icon,
    this.blurb, {
    required this.issues,
    this.addressLabel = 'Service address',
    this.addressHint = 'Flat 4, 12 Main St, Anna Nagar, Chennai',
    this.descHint = 'Anything the professional should know',
  });
}

const serviceCatalog = <ServiceInfo>[
  ServiceInfo('plumbing', 'Plumbing', Icons.plumbing, 'Leaks, taps, pipes',
      issues: ['Leaking tap', 'Pipe leakage', 'Blocked drain', 'Toilet / flush problem', 'Water tank & motor', 'Bathroom fitting', 'Low water pressure', 'Geyser installation']),
  ServiceInfo('electrical', 'Electrical', Icons.electrical_services, 'Wiring, switches, fans',
      issues: ['Fan not working', 'Light / switch repair', 'MCB / fuse tripping', 'Wiring & short circuit', 'Inverter / UPS', 'New point installation', 'Doorbell / intercom', 'Meter board work']),
  ServiceInfo('ac_repair', 'AC Repair', Icons.ac_unit, 'Service, gas, installation',
      issues: ['AC not cooling', 'AC service / cleaning', 'Gas refilling', 'AC installation', 'Water leakage', 'Strange noise', 'Remote / PCB problem']),
  ServiceInfo('appliance_repair', 'Fridge & Washing Machine', Icons.local_laundry_service, 'Fridge, washing machine, TV',
      issues: ['Fridge not cooling', 'Fridge water leakage', 'Washing machine not draining', 'Washing machine not spinning', 'Washing machine noise', 'Microwave / oven repair', 'TV repair', 'RO water purifier service', 'Chimney / geyser repair']),
  ServiceInfo('cleaning', 'Home Cleaning', Icons.cleaning_services, 'Deep & regular cleaning',
      issues: ['Full home deep cleaning', 'Kitchen cleaning', 'Bathroom cleaning', 'Sofa & carpet cleaning', 'Water tank cleaning', 'Window / glass cleaning', 'Move-in / move-out cleaning']),
  ServiceInfo('painting', 'Painting', Icons.format_paint, 'Interior & exterior',
      issues: ['Interior painting', 'Exterior painting', 'Wall putty', 'Waterproofing', 'Damp / seepage', 'Texture & design', 'Wood polish', 'Touch-up work']),
  ServiceInfo('carpentry', 'Carpentry', Icons.carpenter, 'Doors, furniture, repairs',
      issues: ['Door repair', 'Window repair', 'Furniture repair', 'Lock & hinge fixing', 'Modular kitchen', 'Wardrobe work', 'Bed / table assembly', 'Wood polish']),
  ServiceInfo('pest_control', 'Pest Control', Icons.pest_control, 'Termites, cockroaches',
      issues: ['Cockroaches', 'Termites', 'Bed bugs', 'Mosquitoes', 'Rodents', 'Ants', 'General pest control']),
  ServiceInfo('acting_driver', 'Acting Driver', Icons.drive_eta, 'A driver for your own car',
      issues: ['Hourly driver', 'Outstation trip', 'One-way drop', 'Night drive / after party', 'Airport pickup & drop', 'Daily commute'],
      addressLabel: 'Pickup location',
      addressHint: 'Where should the driver reach you?',
      descHint: 'Destination, car type (manual / automatic), hours needed'),
  ServiceInfo('handyman', 'General Technician', Icons.handyman, 'All small home repairs',
      issues: ['Curtain rod / blinds fitting', 'TV wall mounting', 'Furniture assembly', 'Drilling & hanging', 'Lock repair', 'Door bell fitting', 'Small repairs']),
];

ServiceInfo serviceByKey(String key) =>
    serviceCatalog.firstWhere((s) => s.key == key, orElse: () => serviceCatalog.first);

class Booking {
  final int id;
  final String serviceType, title, priority, status, paymentStatus;
  final String? description, address, area, paymentMethod, review, cancelReason;
  final List<String> issues;
  final DateTime? scheduledAt, createdAt;
  final double? price;
  final int? rating;
  final Map<String, dynamic>? technician; // the assigned professional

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
    this.price,
    this.rating,
    this.technician,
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
        price: j['price'] == null ? null : double.tryParse(j['price'].toString()),
        rating: j['rating'] as int?,
        technician: j['technician'] as Map<String, dynamic>?,
      );

  static DateTime? _dt(dynamic v) => v == null ? null : DateTime.tryParse(v.toString())?.toLocal();

  bool get isPaid => paymentStatus == 'paid';
  bool get isActive => const ['pending', 'accepted', 'in_progress'].contains(status);
}
