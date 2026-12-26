import { apiClient } from './apiClient.js';
import {
  mapAsset,
  mapComplaint,
  mapDocument,
  mapPassportRecord,
  mapProperty,
  unwrapItems,
} from './mappers.js';

export const passportService = {
  async getPropertyPassport(propertyId = 'all') {
    const propsRes = await apiClient.get('/api/v1/properties', {
      params: { page_size: 100 },
    });
    const properties = unwrapItems(propsRes.data).map((p) => mapProperty(p));
    const targetProperties =
      propertyId && propertyId !== 'all'
        ? properties.filter((p) => p.id === String(propertyId))
        : properties;

    const results = await Promise.allSettled(
      targetProperties.map((p) =>
        Promise.all([
          apiClient.get(`/api/v1/properties/${p.id}/passport`),
          apiClient.get('/api/v1/complaints', { params: { property_id: p.id, page_size: 100 } }),
        ])
      )
    );

    const assets = [];
    const records = [];
    const complaints = [];
    const documents = [];

    results.forEach((res, idx) => {
      if (res.status !== 'fulfilled') return;
      const prop = targetProperties[idx];
      const [passportRes, complaintsRes] = res.value;
      const pData = passportRes.data || {};
      const propAssets = unwrapItems(pData.assets).map(mapAsset);
      const assetNameMap = Object.fromEntries(propAssets.map((a) => [a.id, a.name]));

      assets.push(...propAssets);
      records.push(
        ...unwrapItems(pData.maintenance_records).map((r) => mapPassportRecord(r, assetNameMap))
      );
      documents.push(...unwrapItems(pData.documents).map((d) => mapDocument(d, prop.name)));
      complaints.push(...unwrapItems(complaintsRes.data).map(mapComplaint));
    });

    return {
      properties,
      selectedProperty:
        propertyId && propertyId !== 'all' ? targetProperties[0] || null : null,
      units: [],
      assets,
      records: records.sort((a, b) => String(b.date).localeCompare(String(a.date))),
      complaints,
      documents,
    };
  },
};
