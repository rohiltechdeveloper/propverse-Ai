import 'package:flutter/material.dart';

class ServiceInfo {
  final String key;
  final String label;
  final IconData icon;
  final String hint;
  const ServiceInfo(this.key, this.label, this.icon, this.hint);
}

const serviceCatalog = [
  ServiceInfo('plumber', 'Plumber', Icons.plumbing, 'Leaks, taps, pipes'),
  ServiceInfo('electrician', 'Electrician', Icons.electrical_services,
      'Wiring, fans, switches'),
  ServiceInfo('painter', 'Painter', Icons.format_paint, 'Walls, ceilings, doors'),
  ServiceInfo('carpenter', 'Carpenter', Icons.carpenter,
      'Furniture, doors, cupboards'),
  ServiceInfo('ac_technician', 'AC Repair', Icons.ac_unit,
      'Service, gas, repair'),
  ServiceInfo('cleaner', 'Cleaner', Icons.cleaning_services,
      'Home and deep cleaning'),
  ServiceInfo('pest_control', 'Pest Control', Icons.pest_control,
      'Termite, cockroach, rats'),
  ServiceInfo('gardener', 'Gardener', Icons.yard, 'Garden and plants'),
  ServiceInfo('appliance_repair', 'Appliance Repair', Icons.build,
      'Fridge, washing machine, TV'),
  ServiceInfo('acting_driver', 'Acting Driver', Icons.directions_car,
      'Driver for your own car'),
];

ServiceInfo serviceInfo(String? key) => serviceCatalog.firstWhere(
      (s) => s.key == key,
      orElse: () =>
          const ServiceInfo('general', 'General', Icons.handyman, 'Other'),
    );

const maxServices = 3;

/// The backend saves services as "electrician,ac_technician".
List<String> userServices(String? value) =>
    (value ?? '').split(',').where((k) => k.isNotEmpty).toList();

String servicesLabel(String? value) =>
    userServices(value).map((k) => serviceInfo(k).label).join(', ');
