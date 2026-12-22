import { useState, useEffect, useCallback, useRef } from 'react';
import { Box, Typography, Card, CardContent, Chip, Button, CircularProgress, IconButton, Tooltip, Dialog, DialogTitle, DialogContent, DialogActions, TextField, Skeleton } from '@mui/material';
import AddIcon from '@mui/icons-material/Add';
import UploadFileIcon from '@mui/icons-material/UploadFile';
import RefreshIcon from '@mui/icons-material/Refresh';
import DownloadIcon from '@mui/icons-material/Download';
import DeleteOutlineIcon from '@mui/icons-material/DeleteOutline';
import TrendingDownIcon from '@mui/icons-material/TrendingDown';
import TrendingUpIcon from '@mui/icons-material/TrendingUp';
import ScienceIcon from '@mui/icons-material/Science';
import MedicalServicesIcon from '@mui/icons-material/MedicalServices';
import { LabResultsChart } from '../components/LabResultsChart';
import { CBCResults } from '../components/CBCResults';
import { useCanEdit } from '../hooks/useCanEdit';
import { useReadOnly } from '../hooks/useReadOnly';
import { useAuth } from '../context/AuthContext';
import { apiClient } from '../api';
import { TreatmentTimeline } from '../components/TreatmentTimeline';
import { LabSummaryTable } from '../components/LabSummaryTable';
import { MilestoneCards } from '../components/MilestoneCards';
import { WarningBanner } from '../components/WarningBanner';
import { MedicalDisclaimer } from '../components/MedicalDisclaimer';
import { formatDate } from '../utils/formatDate';
import { DataEntryDialog } from '../components/DataEntryDialog';
import { TreatmentEntryDialog } from '../components/TreatmentEntryDialog';
import { FileUploadDialog } from '../components/FileUploadDialog';
import { CheckupRecords } from '../components/CheckupRecords';
import { NextCheckup } from '../components/NextCheckup';
import { useTheme } from '../theme/ThemeProvider';

interface SummaryData {
  latest_values: Record<string, { value: string; unit: string; test_date: string }>;
  current_treatment: { drug_name: string; dosage_mg: number; start_date: string } | null;
  warnings: { severity: string; condition: string; message: string }[];
  milestones: { milestone_type: string; achieved: boolean; achieved_date: string | null }[];
  total_results: number;
}

interface LabResultItem {
  id: number;
  test_type: string;
  value: string;
  unit: string;
  test_date: string;
  reference_range: string | null;
  notes: string | null;
}

interface GroupedLabs {
  bcr_abl1: { value: string; test_date: string }[];
  cbc_platelets: { value: string; test_date: string }[];
  cbc_hemoglobin: { value: string; test_date: string }[];
  cbc_wbc: { value: string; test_date: string }[];
  cbc_rbc: { value: string; test_date: string }[];
  all: LabResultItem[];
}

interface TreatmentItem {
  id: number;
  drug_name: string;
  dosage_mg: number;
  start_date: string;
  end_date: string | null;
  reason_for_change: string | null;
}

interface CheckupRecordItem {
  id: number;
  checkup_date: string;
  doctor_advice: string | null;
  medications_bought: string | null;
  medication_cost: string | null;
  created_at: string;
}

interface NextCheckupData {
  date: string | null;
  bring_items: string | null;
}

interface CachedDashboard {
  summary?: SummaryData;
  labs?: GroupedLabs;
  treatments?: TreatmentItem[];
  checkups?: CheckupRecordItem[];
  nextCheckup?: NextCheckupData;
}

// Per-(user, patient) in-memory cache so switching tabs shows cached data
// immediately while refreshing silently in the background.
const dashboardCache = new Map<string, CachedDashboard>();

function groupLabResults(items: LabResultItem[]): GroupedLabs {
  const byType = (type: string) =>
    items
      .filter((r) => r.test_type === type)
      .map((r) => ({ value: r.value, test_date: r.test_date }));
  return {
    bcr_abl1: byType('bcr_abl1'),
    cbc_platelets: byType('cbc_platelets'),
    cbc_hemoglobin: byType('cbc_hemoglobin'),
    cbc_wbc: byType('cbc_wbc'),
    cbc_rbc: byType('cbc_rbc'),
    all: items,
  };
}

function SectionError({ label, onRetry }: { label: string; onRetry: () => void }) {
  return (
    <Box
      sx={{
        p: 2.5,
        borderRadius: 2,
        border: '1px solid',
        borderColor: 'divider',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 2,
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <ScienceIcon sx={{ fontSize: 18, color: 'text.secondary', opacity: 0.5 }} />
        <Typography variant="body2" color="text.secondary">
          Could not load {label}
        </Typography>
      </Box>
      <Button variant="outlined" size="small" onClick={onRetry}>
        Retry
      </Button>
    </Box>
  );
}

interface DashboardProps {
  refreshKey?: number;
}

export const Dashboard = ({ refreshKey = 0 }: DashboardProps) => {
  const { user, activePatientId } = useAuth();
  const cacheKey = user ? `${user.user_id}:${activePatientId ?? 'self'}` : null;
  const cached = cacheKey ? dashboardCache.get(cacheKey) : undefined;

  const [summary, setSummary] = useState<SummaryData | null>(cached?.summary ?? null);
  const [labs, setLabs] = useState<GroupedLabs | null>(cached?.labs ?? null);
  const [treatments, setTreatments] = useState<TreatmentItem[] | null>(cached?.treatments ?? null);
  const [checkups, setCheckups] = useState<CheckupRecordItem[] | null>(cached?.checkups ?? null);
  const [nextCheckup, setNextCheckup] = useState<NextCheckupData | null>(cached?.nextCheckup ?? null);

  const [loadingSections, setLoadingSections] = useState({
    summary: !cached?.summary,
    labs: !cached?.labs,
    treatments: !cached?.treatments,
    checkups: !cached?.checkups,
    reminders: !cached?.nextCheckup,
  });
  const [errorSections, setErrorSections] = useState({
    summary: false,
    labs: false,
    treatments: false,
    checkups: false,
    reminders: false,
  });
  const [silentRefreshing, setSilentRefreshing] = useState(false);

  const [entryOpen, setEntryOpen] = useState(false);
  const [treatmentOpen, setTreatmentOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [resetDialogOpen, setResetDialogOpen] = useState(false);
  const [confirmDialogOpen, setConfirmDialogOpen] = useState(false);
  const [confirmText, setConfirmText] = useState('');
  const [resetting, setResetting] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState('');
  const { mode } = useTheme();
  const readOnly = !useCanEdit();
  // Reset is patient-only: never available while viewing another patient's
  // data, even for editors.
  const canReset = !useReadOnly();
  const requestSeqRef = useRef(0);

  const updateCache = useCallback(
    (patch: Partial<CachedDashboard>) => {
      if (!cacheKey) return;
      const current = dashboardCache.get(cacheKey) ?? {};
      dashboardCache.set(cacheKey, { ...current, ...patch });
    },
    [cacheKey],
  );

  const fetchAllSections = useCallback(
    async (silent: boolean) => {
      const seq = ++requestSeqRef.current;
      const hasCached = cacheKey ? Boolean(dashboardCache.get(cacheKey)) : false;
      if (silent || hasCached) {
        setSilentRefreshing(true);
      } else {
        setLoadingSections({
          summary: true,
          labs: true,
          treatments: true,
          checkups: true,
          reminders: true,
        });
      }
      setErrorSections({
        summary: false,
        labs: false,
        treatments: false,
        checkups: false,
        reminders: false,
      });

      const isStale = () => seq !== requestSeqRef.current;

      const handleAccessDenied = (status: number) => {
        if ((status === 403 || status === 404) && cacheKey) {
          dashboardCache.delete(cacheKey);
          if (!isStale()) {
            setSummary(null);
            setLabs(null);
            setTreatments(null);
            setCheckups(null);
            setNextCheckup(null);
          }
        }
      };

      const fetchSummary = (async () => {
        try {
          const res = await apiClient.get('/api/dashboard');
          if (!res.ok) {
            handleAccessDenied(res.status);
            throw new Error(`HTTP ${res.status}`);
          }
          const result: SummaryData = await res.json();
          if (isStale()) return;
          setSummary(result);
          updateCache({ summary: result });
        } catch (err) {
          console.error('Failed to fetch dashboard summary:', err);
          if (!isStale()) {
            setErrorSections((prev) => ({ ...prev, summary: true }));
          }
        } finally {
          if (!isStale()) {
            setLoadingSections((prev) => ({ ...prev, summary: false }));
          }
        }
      })();

      const fetchLabs = (async () => {
        try {
          const res = await apiClient.get('/api/lab-results');
          if (!res.ok) {
            handleAccessDenied(res.status);
            throw new Error(`HTTP ${res.status}`);
          }
          const items: LabResultItem[] = await res.json();
          const grouped = groupLabResults(Array.isArray(items) ? items : []);
          if (isStale()) return;
          setLabs(grouped);
          updateCache({ labs: grouped });
        } catch (err) {
          console.error('Failed to fetch lab results:', err);
          if (!isStale()) {
            setErrorSections((prev) => ({ ...prev, labs: true }));
          }
        } finally {
          if (!isStale()) {
            setLoadingSections((prev) => ({ ...prev, labs: false }));
          }
        }
      })();

      const fetchTreatments = (async () => {
        try {
          const res = await apiClient.get('/api/treatments');
          if (!res.ok) {
            handleAccessDenied(res.status);
            throw new Error(`HTTP ${res.status}`);
          }
          const result: TreatmentItem[] = await res.json();
          const list = Array.isArray(result) ? result : [];
          if (isStale()) return;
          setTreatments(list);
          updateCache({ treatments: list });
        } catch (err) {
          console.error('Failed to fetch treatments:', err);
          if (!isStale()) {
            setErrorSections((prev) => ({ ...prev, treatments: true }));
          }
        } finally {
          if (!isStale()) {
            setLoadingSections((prev) => ({ ...prev, treatments: false }));
          }
        }
      })();

      const fetchCheckups = (async () => {
        try {
          const res = await apiClient.get('/api/checkup-records');
          if (!res.ok) {
            handleAccessDenied(res.status);
            throw new Error(`HTTP ${res.status}`);
          }
          const result: CheckupRecordItem[] = await res.json();
          const list = Array.isArray(result) ? result : [];
          if (isStale()) return;
          setCheckups(list);
          updateCache({ checkups: list });
        } catch (err) {
          console.error('Failed to fetch checkup records:', err);
          if (!isStale()) {
            setErrorSections((prev) => ({ ...prev, checkups: true }));
          }
        } finally {
          if (!isStale()) {
            setLoadingSections((prev) => ({ ...prev, checkups: false }));
          }
        }
      })();

      const fetchReminders = (async () => {
        try {
          const res = await apiClient.get('/api/checkup-reminders');
          if (!res.ok) {
            handleAccessDenied(res.status);
            throw new Error(`HTTP ${res.status}`);
          }
          const result = await res.json();
          const first = Array.isArray(result) && result.length > 0 ? result[0] : null;
          const next: NextCheckupData = {
            date: first?.reminder_date ?? null,
            bring_items: first?.bring_items ?? null,
          };
          if (isStale()) return;
          setNextCheckup(next);
          updateCache({ nextCheckup: next });
        } catch (err) {
          console.error('Failed to fetch checkup reminders:', err);
          if (!isStale()) {
            setErrorSections((prev) => ({ ...prev, reminders: true }));
          }
        } finally {
          if (!isStale()) {
            setLoadingSections((prev) => ({ ...prev, reminders: false }));
          }
        }
      })();

      await Promise.allSettled([
        fetchSummary,
        fetchLabs,
        fetchTreatments,
        fetchCheckups,
        fetchReminders,
      ]);

      if (!isStale()) {
        setSilentRefreshing(false);
      }
    },
    [cacheKey, updateCache],
  );

  const fetchDashboard = useCallback(() => fetchAllSections(false), [fetchAllSections]);
  const silentRefresh = useCallback(() => fetchAllSections(true), [fetchAllSections]);

  useEffect(() => {
    fetchAllSections(Boolean(cached));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fetchAllSections, refreshKey]);

  const handleDownloadReport = async () => {
    setDownloading(true);
    setDownloadError('');
    try {
      const today = new Date().toISOString().slice(0, 10);
      await apiClient.downloadFile('/api/reports/full.pdf', `cml-report-${today}.pdf`);
    } catch {
      setDownloadError('Could not generate the report. Please try again.');
    } finally {
      setDownloading(false);
    }
  };

  const handleReset = async () => {
    try {
      setResetting(true);
      await apiClient.delete('/api/reset');
      if (cacheKey) dashboardCache.delete(cacheKey);
      setSummary(null);
      setLabs(null);
      setTreatments(null);
      setCheckups(null);
      setNextCheckup(null);
      setConfirmDialogOpen(false);
      setConfirmText('');
      setResetDialogOpen(false);
      await fetchDashboard();
    } catch (error) {
      console.error('Failed to reset dashboard:', error);
    } finally {
      setResetting(false);
    }
  };

  const latestBCR = summary?.latest_values?.bcr_abl1;
  const bcrAchieved = latestBCR ? parseFloat(latestBCR.value) <= 0.1 : false;

  return (
    <Box sx={{ flex: 1, overflow: 'auto', p: 3 }} className="stagger-in">
      {/* ── Header ── */}
      <Box sx={{ mb: 4 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', mb: 1 }}>
          <Typography
            variant="h4"
            sx={{
              fontFamily: '"Space Grotesk", sans-serif',
              fontWeight: 700,
              fontSize: { xs: '1.5rem', sm: '2.125rem' },
            }}
          >
            Dashboard
          </Typography>
          <Box sx={{ display: 'flex', gap: 0.5, alignItems: 'center' }}>
            {silentRefreshing && (
              <CircularProgress size={14} sx={{ color: 'text.secondary', mr: 0.5 }} />
            )}
            <Tooltip title="Refresh data">
              <IconButton
                onClick={silentRefresh}
                size="small"
                sx={{
                  border: '1px solid',
                  borderColor: 'divider',
                  '&:hover': { borderColor: 'primary.main' },
                }}
              >
                <RefreshIcon sx={{ fontSize: 18 }} />
              </IconButton>
            </Tooltip>
            {/* C10: visible but disabled in read-only mode */}
            <Tooltip title={canReset ? 'Delete all records' : "Read-only — you can't edit these records"}>
              <IconButton
                onClick={() => setResetDialogOpen(true)}
                size="small"
                color="error"
                disabled={!canReset}
                sx={{
                  border: '1px solid',
                  borderColor: 'divider',
                  '&:hover': { borderColor: 'error.main' },
                }}
              >
                <DeleteOutlineIcon sx={{ fontSize: 18 }} />
              </IconButton>
            </Tooltip>
          </Box>
        </Box>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
          Your treatment snapshot — updated as you log results
        </Typography>
        <Box sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
          <Tooltip title={readOnly ? "Read-only — you can't edit these records" : ''}>
            <span>
              <Button
                variant="contained"
                size="small"
                startIcon={<AddIcon sx={{ fontSize: 16 }} />}
                onClick={() => setEntryOpen(true)}
                disabled={readOnly}
                sx={{
                  background: 'linear-gradient(135deg, #E8573A 0%, #C4432B 100%)',
                  boxShadow: '0 2px 8px rgba(232, 87, 58, 0.25)',
                }}
              >
                Add result
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={readOnly ? "Read-only — you can't edit these records" : ''}>
            <span>
              <Button
                variant="outlined"
                size="small"
                startIcon={<MedicalServicesIcon sx={{ fontSize: 16 }} />}
                onClick={() => setTreatmentOpen(true)}
                disabled={readOnly}
              >
                Add treatment
              </Button>
            </span>
          </Tooltip>
          <Tooltip title={readOnly ? "Read-only — you can't edit these records" : ''}>
            <span>
              <Button
                variant="outlined"
                size="small"
                startIcon={<UploadFileIcon sx={{ fontSize: 16 }} />}
                onClick={() => setUploadOpen(true)}
                disabled={readOnly}
              >
                Upload
              </Button>
            </span>
          </Tooltip>
          {/* Download stays enabled in read-only mode: exporting is not editing */}
          <Button
            variant="outlined"
            size="small"
            startIcon={downloading ? <CircularProgress size={14} /> : <DownloadIcon sx={{ fontSize: 16 }} />}
            onClick={handleDownloadReport}
            disabled={downloading}
          >
            {downloading ? 'Preparing…' : 'Download report'}
          </Button>
        </Box>
        {downloadError && (
          <Typography variant="caption" color="error" sx={{ display: 'block', mt: 0.75 }}>
            {downloadError}
          </Typography>
        )}
      </Box>

      {/* ── Warnings ── */}
      {summary && summary.warnings.length > 0 && <WarningBanner warnings={summary.warnings} />}

      {/* ── Next Checkup ── */}
      <Box sx={{ mb: 3 }}>
        {loadingSections.reminders && !nextCheckup ? (
          <Skeleton variant="rounded" height={84} sx={{ borderRadius: 2 }} />
        ) : errorSections.reminders && !nextCheckup ? (
          <SectionError label="next checkup" onRetry={silentRefresh} />
        ) : (
          <NextCheckup date={nextCheckup?.date ?? null} bringItems={nextCheckup?.bring_items ?? null} />
        )}
      </Box>

      {/* ── Thesis: BCR-ABL1 ── */}
      {loadingSections.summary && !summary ? (
        <Skeleton variant="rounded" height={176} sx={{ borderRadius: 2, mb: 4 }} />
      ) : errorSections.summary && !summary ? (
        <Box sx={{ mb: 4 }}>
          <SectionError label="your BCR-ABL1 summary" onRetry={silentRefresh} />
        </Box>
      ) : (
        <Card
          elevation={0}
          sx={{
            mb: 4,
            overflow: 'visible',
            background: mode === 'dark'
              ? 'linear-gradient(135deg, rgba(232, 87, 58, 0.06) 0%, rgba(42, 157, 143, 0.04) 100%)'
              : 'linear-gradient(135deg, rgba(232, 87, 58, 0.04) 0%, rgba(42, 157, 143, 0.02) 100%)',
            border: '1px solid',
            borderColor: mode === 'dark' ? 'rgba(232, 87, 58, 0.12)' : 'rgba(232, 87, 58, 0.1)',
          }}
        >
          <CardContent sx={{ p: 3.5 }}>
            <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, alignItems: { xs: 'flex-start', sm: 'flex-start' }, justifyContent: 'space-between', mb: 2, gap: 2 }}>
              <Box>
                <Typography
                  variant="caption"
                  sx={{
                    color: 'text.secondary',
                    textTransform: 'uppercase',
                    letterSpacing: '0.08em',
                    fontWeight: 600,
                    fontSize: '0.6rem',
                  }}
                >
                  BCR-ABL1 International Scale
                </Typography>
                <Box sx={{ display: 'flex', alignItems: 'baseline', gap: 1, mt: 1 }}>
                  <Typography
                    className="gradient-text"
                    sx={{
                      fontFamily: '"Space Grotesk", sans-serif',
                      fontSize: { xs: '2.25rem', sm: '3rem' },
                      fontWeight: 700,
                      lineHeight: 1,
                      letterSpacing: '-0.03em',
                    }}
                  >
                    {latestBCR ? latestBCR.value : '—'}
                  </Typography>
                  {latestBCR && (
                    <Typography variant="body1" color="text.secondary" sx={{ fontWeight: 500 }}>
                      {latestBCR.unit}
                    </Typography>
                  )}
                </Box>
              </Box>

              {latestBCR && (
                <Box sx={{ textAlign: 'right' }}>
                  <Chip
                    size="small"
                    icon={bcrAchieved ? <TrendingDownIcon sx={{ fontSize: 14 }} /> : <TrendingUpIcon sx={{ fontSize: 14 }} />}
                    label={bcrAchieved ? 'Major molecular response' : 'Above MMR threshold'}
                    color={bcrAchieved ? 'success' : 'warning'}
                    sx={{ fontWeight: 500, fontSize: '0.7rem' }}
                  />
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
                    Last tested: {formatDate(latestBCR.test_date)}
                  </Typography>
                </Box>
              )}
            </Box>

            <Typography variant="body2" color="text.secondary" sx={{ maxWidth: 500, lineHeight: 1.6 }}>
              {bcrAchieved
                ? 'Your BCR-ABL1 level is within the major molecular response range (≤ 0.1%). This is a strong indicator that your treatment is working effectively.'
                : latestBCR
                ? 'Your BCR-ABL1 is above the MMR threshold (≤ 0.1%). Continue following your treatment plan and discuss results with your doctor.'
                : 'Add a lab result to see your BCR-ABL1 trend and response assessment.'}
            </Typography>
          </CardContent>
        </Card>
      )}

      {/* ── BCR-ABL1 Trend ── */}
      <Typography
        variant="h6"
        sx={{
          fontFamily: '"Space Grotesk", sans-serif',
          fontWeight: 600,
          mb: 1.5,
        }}
      >
        BCR-ABL1 trend
      </Typography>
      <Box sx={{ mb: 4 }}>
        {loadingSections.labs && !labs ? (
          <Skeleton variant="rounded" height={260} sx={{ borderRadius: 2 }} />
        ) : errorSections.labs && !labs ? (
          <SectionError label="BCR-ABL1 trend" onRetry={silentRefresh} />
        ) : (
          <LabResultsChart testType="bcr_abl1" data={labs?.bcr_abl1 ?? []} />
        )}
      </Box>

      {/* ── Blood Counts ── */}
      <Typography
        variant="h6"
        sx={{
          fontFamily: '"Space Grotesk", sans-serif',
          fontWeight: 600,
          mb: 2,
        }}
      >
        Blood counts
      </Typography>
      <Box sx={{ display: 'flex', flexDirection: 'column', gap: 2, mb: 4 }}>
        {loadingSections.labs && !labs ? (
          [0, 1, 2, 3].map((i) => (
            <Skeleton key={i} variant="rounded" height={220} sx={{ borderRadius: 2 }} />
          ))
        ) : errorSections.labs && !labs ? (
          <SectionError label="blood counts" onRetry={silentRefresh} />
        ) : (
          <>
            <Card elevation={0}>
              <CardContent sx={{ p: 2.5 }}>
                <CBCResults testType="cbc_platelets" title="Platelets" unit="K/µL" data={labs?.cbc_platelets ?? []} />
              </CardContent>
            </Card>
            <Card elevation={0}>
              <CardContent sx={{ p: 2.5 }}>
                <CBCResults testType="cbc_hemoglobin" title="Hemoglobin" unit="g/dL" data={labs?.cbc_hemoglobin ?? []} />
              </CardContent>
            </Card>
            <Card elevation={0}>
              <CardContent sx={{ p: 2.5 }}>
                <CBCResults testType="cbc_wbc" title="White Blood Cells" unit="K/µL" data={labs?.cbc_wbc ?? []} />
              </CardContent>
            </Card>
            <Card elevation={0}>
              <CardContent sx={{ p: 2.5 }}>
                <CBCResults testType="cbc_rbc" title="Red Blood Cells" unit="M/µL" data={labs?.cbc_rbc ?? []} />
              </CardContent>
            </Card>
          </>
        )}
      </Box>

      {/* ── Lab Summary Table ── */}
      <Box sx={{ mb: 4 }}>
        {loadingSections.labs && !labs ? (
          <Skeleton variant="rounded" height={200} sx={{ borderRadius: 2 }} />
        ) : errorSections.labs && !labs ? (
          <SectionError label="lab summary table" onRetry={silentRefresh} />
        ) : (
          <LabSummaryTable refreshKey={refreshKey} onRefresh={silentRefresh} data={labs?.all ?? []} />
        )}
      </Box>

      {/* ── Checkup Records ── */}
      <Box sx={{ mb: 4 }}>
        {loadingSections.checkups && !checkups ? (
          <Skeleton variant="rounded" height={160} sx={{ borderRadius: 2 }} />
        ) : errorSections.checkups && !checkups ? (
          <SectionError label="checkup records" onRetry={silentRefresh} />
        ) : (
          <CheckupRecords data={checkups ?? []} />
        )}
      </Box>

      {/* ── Treatment History ── */}
      <Typography
        variant="h6"
        sx={{
          fontFamily: '"Space Grotesk", sans-serif',
          fontWeight: 600,
          mb: 1.5,
        }}
      >
        Treatment history
      </Typography>
      <Box sx={{ mb: 4 }}>
        {loadingSections.treatments && !treatments ? (
          <Skeleton variant="rounded" height={140} sx={{ borderRadius: 2 }} />
        ) : errorSections.treatments && !treatments ? (
          <SectionError label="treatment history" onRetry={silentRefresh} />
        ) : (
          <TreatmentTimeline data={treatments ?? []} />
        )}
      </Box>

      {/* ── Achievements ── */}
      <Typography
        variant="h6"
        sx={{
          fontFamily: '"Space Grotesk", sans-serif',
          fontWeight: 600,
          mb: 1.5,
        }}
      >
        Milestones
      </Typography>
      {loadingSections.summary && !summary ? (
        <Skeleton variant="rounded" height={120} sx={{ borderRadius: 2 }} />
      ) : errorSections.summary && !summary ? (
        <SectionError label="milestones" onRetry={silentRefresh} />
      ) : (
        <MilestoneCards milestones={summary?.milestones ?? []} />
      )}

      {/* ── Disclaimer ── */}
      <Box
        sx={{
          mt: 5,
          pt: 3,
          borderTop: '1px solid',
          borderColor: 'divider',
        }}
      >
        <MedicalDisclaimer sx={{ opacity: 0.6 }} />
      </Box>

      {/* ── Reset Dialog (Step 1) ── */}
      <Dialog
        open={resetDialogOpen}
        onClose={() => setResetDialogOpen(false)}
        PaperProps={{ sx: { borderRadius: 3, minWidth: { xs: 'auto', sm: 400 }, mx: { xs: 2, sm: 0 } } }}
      >
        <DialogTitle sx={{ fontFamily: '"Space Grotesk", sans-serif', fontWeight: 600 }}>
          Delete all records?
        </DialogTitle>
        <DialogContent>
          <Typography color="text.secondary" variant="body2">
            This will permanently delete all your lab results, treatments, and milestone data.
            This action cannot be undone.
          </Typography>
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2.5 }}>
          <Button onClick={() => setResetDialogOpen(false)} color="inherit">
            Cancel
          </Button>
          <Button
            onClick={() => {
              setResetDialogOpen(false);
              setConfirmDialogOpen(true);
            }}
            color="error"
            variant="contained"
          >
            Continue
          </Button>
        </DialogActions>
      </Dialog>

      {/* ── Confirm Dialog (Step 2 - type to confirm) ── */}
      <Dialog
        open={confirmDialogOpen}
        onClose={() => {
          setConfirmDialogOpen(false);
          setConfirmText('');
        }}
        PaperProps={{ sx: { borderRadius: 3, minWidth: { xs: 'auto', sm: 400 }, mx: { xs: 2, sm: 0 } } }}
      >
        <DialogTitle sx={{ fontFamily: '"Space Grotesk", sans-serif', fontWeight: 600 }}>
          Type DELETE to confirm
        </DialogTitle>
        <DialogContent>
          <Typography color="text.secondary" variant="body2" sx={{ mb: 2 }}>
            This action is permanent and cannot be undone. All lab results, treatments,
            and milestone data will be erased.
          </Typography>
          <TextField
            autoFocus
            fullWidth
            placeholder="Type DELETE"
            value={confirmText}
            onChange={(e) => setConfirmText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && confirmText === 'DELETE') handleReset();
            }}
            error={confirmText.length > 0 && confirmText !== 'DELETE'}
            helperText={confirmText.length > 0 && confirmText !== 'DELETE' ? 'Type exactly "DELETE"' : ''}
            sx={{ mt: 1 }}
          />
        </DialogContent>
        <DialogActions sx={{ px: 3, pb: 2.5 }}>
          <Button
            onClick={() => {
              setConfirmDialogOpen(false);
              setConfirmText('');
            }}
            color="inherit"
          >
            Cancel
          </Button>
          <Button
            onClick={handleReset}
            color="error"
            variant="contained"
            disabled={confirmText !== 'DELETE' || resetting}
            startIcon={resetting ? <CircularProgress size={16} /> : <DeleteOutlineIcon />}
          >
            {resetting ? 'Deleting...' : 'Delete everything'}
          </Button>
        </DialogActions>
      </Dialog>

      {/* ── Dialogs ── */}
      <DataEntryDialog open={entryOpen} onClose={() => setEntryOpen(false)} onSaved={silentRefresh} />
      <TreatmentEntryDialog open={treatmentOpen} onClose={() => setTreatmentOpen(false)} onSaved={silentRefresh} />
      <FileUploadDialog open={uploadOpen} onClose={() => setUploadOpen(false)} onSaved={silentRefresh} />
    </Box>
  );
};
