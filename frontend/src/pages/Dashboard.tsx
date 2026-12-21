import { useState, useEffect, useCallback } from 'react';
import { Box, Typography, Card, CardContent, Chip, Button, CircularProgress, IconButton, Tooltip, Dialog, DialogTitle, DialogContent, DialogActions, TextField } from '@mui/material';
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

interface DashboardData {
  latest_values: Record<string, { value: string; unit: string; test_date: string }>;
  current_treatment: { drug_name: string; dosage_mg: number; start_date: string } | null;
  warnings: { severity: string; condition: string; message: string }[];
  milestones: { milestone_type: string; achieved: boolean; achieved_date: string | null }[];
  total_results: number;
  lab_results: {
    bcr_abl1: { value: string; test_date: string }[];
    cbc_platelets: { value: string; test_date: string }[];
    cbc_hemoglobin: { value: string; test_date: string }[];
    cbc_wbc: { value: string; test_date: string }[];
    cbc_rbc: { value: string; test_date: string }[];
    all: { id: number; test_type: string; value: string; unit: string; test_date: string; reference_range: string | null; notes: string | null }[];
  };
  treatments: { id: number; drug_name: string; dosage_mg: number; start_date: string; end_date: string | null; reason_for_change: string | null }[];
  checkup_records: { id: number; checkup_date: string; doctor_advice: string | null; medications_bought: string | null; medication_cost: string | null; created_at: string }[];
  next_checkup: { date: string | null; bring_items: string | null };
}

interface DashboardProps {
  refreshKey?: number;
}

export const Dashboard = ({ refreshKey = 0 }: DashboardProps) => {
  const [data, setData] = useState<DashboardData | null>(null);
  const [loading, setLoading] = useState(true);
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

  const fetchDashboard = useCallback(async () => {
    try {
      setLoading(true);
      const response = await apiClient.get('/api/dashboard/full');
      const result = await response.json();
      setData(result);
    } catch (error) {
      console.error('Failed to fetch dashboard:', error);
    } finally {
      setLoading(false);
    }
  }, []);

  const silentRefresh = useCallback(async () => {
    try {
      setSilentRefreshing(true);
      const response = await apiClient.get('/api/dashboard/full');
      const result = await response.json();
      setData(result);
    } catch (error) {
      console.error('Failed to refresh dashboard:', error);
    } finally {
      setSilentRefreshing(false);
    }
  }, []);

  useEffect(() => {
    fetchDashboard();
  }, [fetchDashboard, refreshKey]);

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

  if (loading) {
    return (
      <Box
        sx={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 2,
        }}
      >
        <CircularProgress size={32} sx={{ color: 'primary.main' }} />
        <Typography variant="body2" color="text.secondary">
          Loading your data...
        </Typography>
        <MedicalDisclaimer sx={{ opacity: 0.6, maxWidth: 420, textAlign: 'center' }} />
      </Box>
    );
  }

  if (!data) {
    return (
      <Box
        sx={{
          flex: 1,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 2,
        }}
      >
        <ScienceIcon sx={{ fontSize: 48, color: 'text.secondary', opacity: 0.3 }} />
        <Typography color="text.secondary" variant="body2">
          Could not load your lab data
        </Typography>
        <Button variant="outlined" size="small" onClick={fetchDashboard}>
          Try again
        </Button>
        <MedicalDisclaimer sx={{ opacity: 0.6, maxWidth: 420, textAlign: 'center' }} />
      </Box>
    );
  }

  const latestBCR = data.latest_values?.bcr_abl1;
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
                onClick={fetchDashboard}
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
      {data.warnings.length > 0 && <WarningBanner warnings={data.warnings} />}

      {/* ── Next Checkup ── */}
      <Box sx={{ mb: 3 }}>
        <NextCheckup date={data.next_checkup.date} bringItems={data.next_checkup.bring_items} />
      </Box>

      {/* ── Thesis: BCR-ABL1 ── */}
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
        <LabResultsChart testType="bcr_abl1" data={data.lab_results.bcr_abl1} />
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
        <Card elevation={0}>
          <CardContent sx={{ p: 2.5 }}>
            <CBCResults testType="cbc_platelets" title="Platelets" unit="K/µL" data={data.lab_results.cbc_platelets} />
          </CardContent>
        </Card>
        <Card elevation={0}>
          <CardContent sx={{ p: 2.5 }}>
            <CBCResults testType="cbc_hemoglobin" title="Hemoglobin" unit="g/dL" data={data.lab_results.cbc_hemoglobin} />
          </CardContent>
        </Card>
        <Card elevation={0}>
          <CardContent sx={{ p: 2.5 }}>
            <CBCResults testType="cbc_wbc" title="White Blood Cells" unit="K/µL" data={data.lab_results.cbc_wbc} />
          </CardContent>
        </Card>
        <Card elevation={0}>
          <CardContent sx={{ p: 2.5 }}>
            <CBCResults testType="cbc_rbc" title="Red Blood Cells" unit="M/µL" data={data.lab_results.cbc_rbc} />
          </CardContent>
        </Card>
      </Box>

      {/* ── Lab Summary Table ── */}
      <Box sx={{ mb: 4 }}>
        <LabSummaryTable refreshKey={refreshKey} onRefresh={silentRefresh} data={data.lab_results.all} />
      </Box>

      {/* ── Checkup Records ── */}
      <Box sx={{ mb: 4 }}>
        <CheckupRecords data={data.checkup_records} />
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
        <TreatmentTimeline data={data.treatments} />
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
      <MilestoneCards milestones={data.milestones} />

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
