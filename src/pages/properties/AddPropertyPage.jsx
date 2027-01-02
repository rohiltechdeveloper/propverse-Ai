import { useMemo, useState } from 'react';
import {
  ArrowLeft,
  ArrowRight,
  Building2,
  CheckCircle2,
  FileCheck2,
  FileUp,
  ImagePlus,
  Info,
  Loader2,
  ShieldAlert,
  X,
} from 'lucide-react';
import { Link, useNavigate, useOutletContext } from 'react-router-dom';
import { toast } from 'sonner';
import { PageHeader } from '../../components/common/PageHeader';
import { getRequiredLegalChecklist, PROPERTY_TYPES } from '../../constants/domain';
import { propertyService } from '../../services/propertyService';

const STEPS = [
  { num: 1, title: 'Category & Purpose' },
  { num: 2, title: 'Property Details' },
  { num: 3, title: 'Legal Documents' },
  { num: 4, title: 'Review & Submit' },
];

export function AddPropertyPage() {
  const navigate = useNavigate();
  const outletCtx = useOutletContext();
  const [step, setStep] = useState(1);
  const [submitting, setSubmitting] = useState(false);
  const [selectedFiles, setSelectedFiles] = useState({});
  const [photos, setPhotos] = useState([]); // { file, previewUrl }[]

  const [form, setForm] = useState({
    category: 'Residential',
    ownershipType: 'sole',
    purpose: 'manage_only',
    hasMortgage: false,
    name: '',
    propertyType: PROPERTY_TYPES[0],
    district: '',
    address: '',
    floors: '',
    totalUnits: '',
    bedrooms: '',
    bathrooms: '',
    kitchens: '',
    livingRooms: '',
    yearBuilt: '',
    totalAreaSqFt: '',
    makaniNumber: '',
    titleDeedNumber: '',
    masterCommunity: '',
    dewaPremiseNumber: '',
    summary: '',
  });

  const isSelling = form.purpose === 'sale' || form.purpose === 'both';

  const checklist = useMemo(
    () =>
      getRequiredLegalChecklist({
        category: form.category,
        ownershipType: form.ownershipType,
        hasMortgage: form.hasMortgage,
      }),
    [form.category, form.ownershipType, form.hasMortgage]
  );

  const totalDocs = useMemo(
    () => checklist.reduce((s, g) => s + g.docs.length, 0),
    [checklist]
  );
  const uploadedCount = Object.keys(selectedFiles).length;

  const update = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));

  const handleFileChange = (docKey, file) => {
    if (!file) return;
    setSelectedFiles((prev) => ({ ...prev, [docKey]: file }));
  };

  const handleAddPhotos = (fileList) => {
    const incoming = Array.from(fileList || []).filter((f) =>
      ['image/jpeg', 'image/png', 'image/webp'].includes(f.type)
    );
    if (!incoming.length) return;
    const roomLeft = Math.max(0, 5 - photos.length);
    if (roomLeft === 0) {
      toast.info('Maximum 5 property photos allowed.');
      return;
    }
    const accepted = incoming.slice(0, roomLeft).map((file) => ({
      file,
      previewUrl: URL.createObjectURL(file),
    }));
    if (incoming.length > roomLeft) {
      toast.info(`Only ${roomLeft} more photo(s) added (max 5 total).`);
    }
    setPhotos((prev) => [...prev, ...accepted]);
  };

  const handleRemovePhoto = (index) => {
    setPhotos((prev) => {
      const target = prev[index];
      if (target?.previewUrl) URL.revokeObjectURL(target.previewUrl);
      return prev.filter((_, idx) => idx !== index);
    });
  };

  const validateStep2 = () => {
    if (!form.name.trim() || !form.address.trim()) {
      toast.error('Please enter property name and address.');
      return false;
    }
    if (photos.length < 4 || photos.length > 5) {
      toast.error('Please upload between 4 and 5 property photos.');
      return false;
    }
    if (isSelling) {
      if (form.bedrooms === '' || form.kitchens === '' || form.livingRooms === '') {
        toast.error('When selling a property, please specify Bedrooms, Kitchens, and Living Rooms.');
        return false;
      }
    }
    return true;
  };

  const handleSubmit = async () => {
    if (!form.name.trim() || !form.address.trim()) {
      toast.error('Property name and address are required.');
      setStep(2);
      return;
    }
    setSubmitting(true);
    try {
      const created = await propertyService.createProperty({
        name: form.name,
        propertyType: form.propertyType,
        district: form.district || 'Dubai',
        address: form.address,
        floors: form.floors,
        totalUnits: form.totalUnits,
        bedrooms: isSelling ? form.bedrooms : undefined,
        bathrooms: isSelling ? form.bathrooms : undefined,
        kitchens: isSelling ? form.kitchens : undefined,
        livingRooms: isSelling ? form.livingRooms : undefined,
        yearBuilt: form.yearBuilt,
        totalAreaSqFt: form.totalAreaSqFt,
        makaniNumber: form.makaniNumber,
        titleDeedNumber: form.titleDeedNumber,
        masterCommunity: form.masterCommunity,
        dewaPremiseNumber: form.dewaPremiseNumber,
        summary: form.summary,
      });
      if (photos.length > 0) {
        try {
          await propertyService.uploadPropertyImages(
            created.id,
            photos.map((p) => p.file)
          );
        } catch {
          toast.info(
            'Property created! Photos will upload once Migration 014 is applied to the database.'
          );
        }
      }
      toast.success(`Property #${created.id} created!`);
      if (uploadedCount > 0) {
        const docEntries = Object.entries(selectedFiles);
        const labelByKey = {};
        checklist.forEach((g) => g.docs.forEach((d) => { labelByKey[d.key] = d.label; }));
        const results = await Promise.allSettled(
          docEntries.map(([docKey, file]) =>
            propertyService.uploadPropertyDocument(created.id, file, {
              title: labelByKey[docKey] || docKey,
              docType: labelByKey[docKey] || 'Title Deed',
              documentTypeHint: docKey,
            })
          )
        );
        const okCount = results.filter((r) => r.status === 'fulfilled').length;
        const failCount = results.length - okCount;
        if (okCount > 0) {
          toast.success(`${okCount} legal document(s) uploaded.`);
        }
        if (failCount > 0) {
          toast.warning(`${failCount} document(s) failed to upload — you can retry in the Legal tab.`);
        }
      }
      await outletCtx?.refreshShellMetadata?.();
      navigate(`/owner/properties/${created.id}`);
    } catch (err) {
      toast.error(err?.message || 'Unable to create property.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div>
        <Link
          to="/owner/properties"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-[#64748B] hover:text-[#0F2442]"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> Back to My Properties
        </Link>
      </div>

      <PageHeader
        title="Add Property"
        subtitle="Register your property and prepare its dynamic legal document verification checklist."
      />

      {/* Stepper */}
      <div className="grid grid-cols-4 gap-2 rounded-2xl border border-[#E5E7EB] bg-white p-2 shadow-xs">
        {STEPS.map((s) => {
          const active = step === s.num;
          const done = step > s.num;
          return (
            <button
              key={s.num}
              type="button"
              onClick={() => (done || s.num <= step ? setStep(s.num) : null)}
              className={`flex flex-col items-center gap-1 rounded-xl px-2 py-2.5 text-center transition-colors ${
                active
                  ? 'bg-[#0F2442] text-white'
                  : done
                    ? 'bg-emerald-50 text-[#006C4A]'
                    : 'text-[#64748B]'
              }`}
            >
              <span className="flex h-6 w-6 items-center justify-center rounded-full text-xs font-bold border border-current">
                {done ? <CheckCircle2 className="h-4 w-4" /> : s.num}
              </span>
              <span className="hidden sm:block text-[11px] font-semibold">{s.title}</span>
            </button>
          );
        })}
      </div>

      {/* Step Content */}
      <div className="rounded-2xl border border-[#E5E7EB] bg-white p-5 sm:p-6 shadow-xs space-y-5">
        {step === 1 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-[#0F172A]">1. Property Category, Ownership & Purpose</h2>
            <p className="text-xs text-[#64748B]">
              Required legal verification documents automatically adapt based on your selections.
            </p>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Property Category</label>
                <div className="mt-2 grid grid-cols-3 gap-2">
                  {['Residential', 'Commercial', 'Institutional'].map((cat) => (
                    <button
                      key={cat}
                      type="button"
                      onClick={() => update('category', cat)}
                      className={`rounded-xl border px-2.5 py-2.5 text-xs font-semibold transition-colors ${
                        form.category === cat
                          ? 'border-[#0F2442] bg-[#0F2442] text-white'
                          : 'border-[#E5E7EB] bg-[#F5F3F6] text-[#0F172A]'
                      }`}
                    >
                      {cat}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Purpose</label>
                <div className="mt-2 grid grid-cols-2 gap-2">
                  {[
                    ['manage_only', 'Manage Only'],
                    ['rent', 'Rent Out'],
                    ['sale', 'Sell'],
                    ['both', 'Sale & Rent'],
                  ].map(([k, label]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => update('purpose', k)}
                      className={`rounded-xl border px-2.5 py-2 text-xs font-semibold transition-colors ${
                        form.purpose === k
                          ? 'border-[#059669] bg-[#059669] text-white'
                          : 'border-[#E5E7EB] bg-[#F5F3F6] text-[#0F172A]'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Ownership Type</label>
                <select
                  value={form.ownershipType}
                  onChange={(e) => update('ownershipType', e.target.value)}
                  className="mt-1.5 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                >
                  <option value="sole">Sole Owner</option>
                  <option value="joint">Joint Ownership</option>
                  <option value="inherited">Inherited Property</option>
                  <option value="company">Company / Corporate Ownership</option>
                  <option value="poa">Power of Attorney (POA)</option>
                </select>
              </div>

              <div className="flex items-end">
                <label className="flex w-full cursor-pointer items-center justify-between rounded-xl border border-[#E5E7EB] bg-[#F5F3F6] px-4 py-2.5">
                  <span className="text-xs font-semibold text-[#0F172A]">Active Mortgage / Loan on Property?</span>
                  <input
                    type="checkbox"
                    checked={form.hasMortgage}
                    onChange={(e) => update('hasMortgage', e.target.checked)}
                    className="h-4 w-4 accent-[#059669]"
                  />
                </label>
              </div>
            </div>
          </div>
        )}

        {step === 2 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-[#0F172A]">2. Property Details</h2>
            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <div className="sm:col-span-2">
                <label className="block text-xs font-semibold text-[#0F172A]">Property Name *</label>
                <input
                  type="text"
                  value={form.name}
                  onChange={(e) => update('name', e.target.value)}
                  placeholder="e.g., Marina Walk Residence"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Property Type</label>
                <select
                  value={form.propertyType}
                  onChange={(e) => update('propertyType', e.target.value)}
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                >
                  {PROPERTY_TYPES.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">City / District</label>
                <input
                  type="text"
                  value={form.district}
                  onChange={(e) => update('district', e.target.value)}
                  placeholder="e.g., Dubai Marina / Chennai"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="block text-xs font-semibold text-[#0F172A]">Full Address *</label>
                <input
                  type="text"
                  value={form.address}
                  onChange={(e) => update('address', e.target.value)}
                  placeholder="Plot, street, building, city, postal code"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                  required
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Total Units</label>
                <input
                  type="number"
                  min={0}
                  value={form.totalUnits}
                  onChange={(e) => update('totalUnits', e.target.value)}
                  placeholder="e.g., 12"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Floors</label>
                <input
                  type="number"
                  min={1}
                  value={form.floors}
                  onChange={(e) => update('floors', e.target.value)}
                  placeholder="e.g., 6"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Title Deed / Registration #</label>
                <input
                  type="text"
                  value={form.titleDeedNumber}
                  onChange={(e) => update('titleDeedNumber', e.target.value)}
                  placeholder="Optional"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-[#0F172A]">Makani / Survey #</label>
                <input
                  type="text"
                  value={form.makaniNumber}
                  onChange={(e) => update('makaniNumber', e.target.value)}
                  placeholder="Optional"
                  className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] px-3 text-sm"
                />
              </div>
              <div className="sm:col-span-2">
                <label className="block text-xs font-semibold text-[#0F172A]">Summary Notes</label>
                <textarea
                  rows={2}
                  value={form.summary}
                  onChange={(e) => update('summary', e.target.value)}
                  placeholder="Key building notes, amenities, or access instructions..."
                  className="mt-1 w-full rounded-xl border border-[#E5E7EB] px-3 py-2 text-sm"
                />
              </div>

              {/* Room Breakdown (Shown for Sale / Both) */}
              {isSelling && (
                <div className="sm:col-span-2 rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 space-y-3">
                  <div>
                    <h3 className="text-xs font-bold uppercase tracking-wide text-[#006C4A]">
                      House Room Breakdown (Required for Sale)
                    </h3>
                    <p className="text-[11px] text-[#64748B]">
                      Help buyers see the exact room layout before booking a viewing.
                    </p>
                  </div>
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                    <div>
                      <label className="block text-xs font-semibold text-[#0F172A]">Bedrooms *</label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={form.bedrooms}
                        onChange={(e) => update('bedrooms', e.target.value)}
                        placeholder="e.g., 3"
                        className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-[#0F172A]">Bathrooms</label>
                      <input
                        type="number"
                        min={0}
                        max={100}
                        value={form.bathrooms}
                        onChange={(e) => update('bathrooms', e.target.value)}
                        placeholder="e.g., 3"
                        className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-[#0F172A]">Kitchens *</label>
                      <input
                        type="number"
                        min={0}
                        max={20}
                        value={form.kitchens}
                        onChange={(e) => update('kitchens', e.target.value)}
                        placeholder="e.g., 1"
                        className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-[#0F172A]">Living Rooms *</label>
                      <input
                        type="number"
                        min={0}
                        max={20}
                        value={form.livingRooms}
                        onChange={(e) => update('livingRooms', e.target.value)}
                        placeholder="e.g., 1"
                        className="mt-1 h-10 w-full rounded-xl border border-[#E5E7EB] bg-white px-3 text-sm"
                      />
                    </div>
                  </div>
                </div>
              )}

              {/* 4-5 Property Photos Uploader */}
              <div className="sm:col-span-2 rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] p-4 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-bold uppercase tracking-wide text-[#0F2442]">
                      Property Photos (4–5 Images Required) *
                    </h3>
                    <p className="text-[11px] text-[#64748B]">
                      Upload clear exterior, living room, kitchen, and bedroom photos (JPG, PNG, or WebP).
                    </p>
                  </div>
                  <span
                    className={`rounded-lg px-2.5 py-1 text-xs font-semibold tabular-nums ${
                      photos.length >= 4 && photos.length <= 5
                        ? 'bg-emerald-50 text-[#006C4A]'
                        : 'bg-amber-50 text-amber-800'
                    }`}
                  >
                    {photos.length}/5 uploaded
                  </span>
                </div>

                <div className="grid grid-cols-3 gap-2.5 sm:grid-cols-5">
                  {photos.map((p, idx) => (
                    <div
                      key={p.previewUrl}
                      className="group relative aspect-square overflow-hidden rounded-xl border border-[#E5E7EB] bg-white"
                    >
                      <img
                        src={p.previewUrl}
                        alt={`Property photo ${idx + 1}`}
                        className="h-full w-full object-cover"
                      />
                      <button
                        type="button"
                        onClick={() => handleRemovePhoto(idx)}
                        aria-label={`Remove photo ${idx + 1}`}
                        className="absolute right-1 top-1 flex h-6 w-6 items-center justify-center rounded-full bg-slate-900/75 text-white hover:bg-[#DC2626]"
                      >
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  ))}
                  {photos.length < 5 && (
                    <label className="flex aspect-square cursor-pointer flex-col items-center justify-center gap-1 rounded-xl border-2 border-dashed border-[#CBD5E1] bg-white text-[11px] font-semibold text-[#64748B] transition-colors hover:border-[#059669] hover:text-[#006C4A]">
                      <ImagePlus className="h-5 w-5" />
                      <span>Add Photo</span>
                      <input
                        type="file"
                        accept="image/jpeg,image/png,image/webp"
                        multiple
                        className="sr-only"
                        onChange={(e) => {
                          handleAddPhotos(e.target.files);
                          e.target.value = '';
                        }}
                      />
                    </label>
                  )}
                </div>
              </div>
            </div>
          </div>
        )}

        {step === 3 && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-semibold text-[#0F172A]">3. Legal Document Checklist</h2>
                <p className="text-xs text-[#64748B]">
                  Tailored for <strong>{form.category}</strong> · <strong>{form.ownershipType}</strong> ownership
                  {form.hasMortgage ? ' · Mortgaged' : ''}.
                </p>
              </div>
              <span className="rounded-lg bg-[#F5F3F6] px-2.5 py-1 text-xs font-semibold text-[#0F2442] tabular-nums">
                {uploadedCount}/{totalDocs} selected
              </span>
            </div>

            <div className="flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-900">
              <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <span>
                <strong>AI Screening Notice:</strong> Automated document checks flag mismatches and missing items only — they are <strong>not guaranteed legal title verification</strong>. File upload connects directly to Vishwa&apos;s Legal Verification Agent once deployed.
              </span>
            </div>

            <div className="space-y-4">
              {checklist.map((group) => (
                <div key={group.key} className="rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] p-4 space-y-2.5">
                  <h3 className="text-xs font-bold uppercase tracking-wide text-[#0F2442]">
                    {group.title}
                  </h3>
                  <div className="space-y-2">
                    {group.docs.map((doc) => {
                      const file = selectedFiles[doc.key];
                      return (
                        <label
                          key={doc.key}
                          className="flex cursor-pointer flex-col gap-2 rounded-xl border border-[#E5E7EB] bg-white p-3 sm:flex-row sm:items-center sm:justify-between hover:border-[#059669]"
                        >
                          <div className="flex items-center gap-2.5 min-w-0">
                            {file ? (
                              <FileCheck2 className="h-4 w-4 shrink-0 text-[#059669]" />
                            ) : (
                              <FileUp className="h-4 w-4 shrink-0 text-[#64748B]" />
                            )}
                            <div className="min-w-0">
                              <p className="truncate text-xs font-semibold text-[#0F172A]">
                                {doc.label}{' '}
                                {doc.required !== false && (
                                  <span className="text-[#DC2626]">*</span>
                                )}
                              </p>
                              <p className="truncate text-[11px] text-[#64748B]">
                                {file ? `${file.name} (${(file.size / 1024).toFixed(0)} KB)` : 'Not Uploaded · PDF, JPG, PNG'}
                              </p>
                            </div>
                          </div>
                          <span className={`shrink-0 rounded-lg px-2.5 py-1 text-[11px] font-semibold ${file ? 'bg-emerald-50 text-[#006C4A]' : 'bg-[#F5F3F6] text-[#0F2442]'}`}>
                            {file ? 'Selected' : 'Choose File'}
                          </span>
                          <input
                            type="file"
                            accept=".pdf,.png,.jpg,.jpeg"
                            className="sr-only"
                            onChange={(e) => handleFileChange(doc.key, e.target.files?.[0])}
                          />
                        </label>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {step === 4 && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold text-[#0F172A]">4. Review & Submit</h2>
            <div className="rounded-xl border border-[#E5E7EB] bg-[#FBF9FC] p-4 space-y-2.5 text-xs">
              <div className="flex items-center gap-2 text-sm font-bold text-[#0F2442]">
                <Building2 className="h-4 w-4 text-[#059669]" />
                {form.name || 'Unnamed Property'}
              </div>
              <p className="text-[#64748B]">{form.address}</p>
              <div className="grid grid-cols-2 gap-2 pt-2 sm:grid-cols-4">
                <div className="rounded-lg bg-white p-2.5 border border-[#E5E7EB]">
                  <p className="text-[#64748B]">Category</p>
                  <p className="font-semibold text-[#0F172A]">{form.category}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E5E7EB]">
                  <p className="text-[#64748B]">Ownership</p>
                  <p className="font-semibold capitalize text-[#0F172A]">{form.ownershipType}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E5E7EB]">
                  <p className="text-[#64748B]">Purpose</p>
                  <p className="font-semibold capitalize text-[#0F172A]">{form.purpose.replace('_', ' ')}</p>
                </div>
                <div className="rounded-lg bg-white p-2.5 border border-[#E5E7EB]">
                  <p className="text-[#64748B]">Docs Selected</p>
                  <p className="font-semibold text-[#006C4A] tabular-nums">{uploadedCount}/{totalDocs}</p>
                </div>
              </div>
              {isSelling && (
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 pt-1">
                  <div className="rounded-lg bg-white p-2 border border-[#E5E7EB]"><span className="text-[#64748B]">Bedrooms:</span> <strong>{form.bedrooms || 0}</strong></div>
                  <div className="rounded-lg bg-white p-2 border border-[#E5E7EB]"><span className="text-[#64748B]">Bathrooms:</span> <strong>{form.bathrooms || 0}</strong></div>
                  <div className="rounded-lg bg-white p-2 border border-[#E5E7EB]"><span className="text-[#64748B]">Kitchens:</span> <strong>{form.kitchens || 0}</strong></div>
                  <div className="rounded-lg bg-white p-2 border border-[#E5E7EB]"><span className="text-[#64748B]">Living Rooms:</span> <strong>{form.livingRooms || 0}</strong></div>
                </div>
              )}
              {photos.length > 0 && (
                <div className="pt-2">
                  <p className="mb-1.5 font-semibold text-[#0F172A]">Property Photos ({photos.length}/5)</p>
                  <div className="grid grid-cols-5 gap-2">
                    {photos.map((p, idx) => (
                      <img key={p.previewUrl} src={p.previewUrl} alt={`Preview ${idx + 1}`} className="aspect-square w-full rounded-lg border border-[#E5E7EB] object-cover" />
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div className="flex items-start gap-2 rounded-xl border border-blue-200 bg-blue-50/60 p-3 text-xs text-blue-900">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-[#0F2442]" />
              <span>
                Clicking <strong>Create Property</strong> saves your property live to the PROPVERSE AI database (`POST /api/v1/properties`).
              </span>
            </div>
          </div>
        )}

        {/* Navigation Footer */}
        <div className="flex items-center justify-between border-t border-[#E5E7EB] pt-4">
          <button
            type="button"
            disabled={step === 1}
            onClick={() => setStep((s) => Math.max(1, s - 1))}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[#E5E7EB] bg-white px-4 py-2.5 text-xs font-semibold text-[#0F172A] disabled:opacity-40"
          >
            <ArrowLeft className="h-4 w-4" /> Back
          </button>

          {step < 4 ? (
            <button
              type="button"
              onClick={() => {
                if (step === 2 && !validateStep2()) {
                  return;
                }
                setStep((s) => Math.min(4, s + 1));
              }}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#0F2442] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#000E26]"
            >
              Continue <ArrowRight className="h-4 w-4" />
            </button>
          ) : (
            <button
              type="button"
              disabled={submitting}
              onClick={handleSubmit}
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#059669] px-5 py-2.5 text-xs font-semibold text-white hover:bg-[#006C4A] disabled:opacity-60"
            >
              {submitting && <Loader2 className="h-4 w-4 animate-spin" />}
              Create Property
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
