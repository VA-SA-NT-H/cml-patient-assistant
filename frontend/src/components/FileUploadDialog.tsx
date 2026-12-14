import { useState, useRef } from 'react';
import { Dialog, DialogTitle, DialogContent, DialogActions, Button, Box, Typography, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Paper, Chip, CircularProgress, Alert } from '@mui/material';
import { apiClient } from '../api';
import { formatDate } from '../utils/formatDate';

interface ParsedRow {
  test_type: string;
  value: string;
  unit: string;
  reference_range?: string | null;
  test_date: string;
  notes: string;
  valid: boolean;
  error: string | null;
}

interface Props {
  open: boolean;
  onClose: () => void;
  onSaved: () => void;
}

export const FileUploadDialog = ({ open, onClose, onSaved }: Props) => {
  const [parsedRows, setParsedRows] = useState<ParsedRow[]>([]);
  const [fileName, setFileName] = useState('');
  const [uploading, setUploading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const getUploadEndpoint = (fileName: string): string => {
    if (fileName.endsWith('.csv')) return '/api/upload-csv';
    if (fileName.endsWith('.pdf')) return '/api/upload-pdf';
    if (/\.(jpg|jpeg|png)$/i.test(fileName)) return '/api/upload-image';
    return '/api/upload-csv';
  };

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    setErrorMsg(null);
    setUploading(true);

    try {
      const formData = new FormData();
      formData.append('file', file);
      const endpoint = getUploadEndpoint(file.name);
      const token = localStorage.getItem('token');
      const response = await fetch(apiClient.scopeUrl(endpoint), {
        method: 'POST',
        credentials: 'include',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        body: formData,
      });
      const body = await response.json();
      if (!response.ok || !Array.isArray(body)) {
        setParsedRows([]);
        setErrorMsg(body?.detail || 'Upload parsing failed');
        return;
      }
      setParsedRows(body);
    } catch (error) {
      console.error('Upload failed:', error);
      setErrorMsg('Failed to upload file');
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  const handleCommit = async () => {
    const validRows = parsedRows.filter(r => r.valid);
    if (validRows.length === 0) return;

    setCommitting(true);
    setErrorMsg(null);
    try {
      const response = await apiClient.post('/api/lab-results/bulk', { results: validRows });
      if (!response.ok) {
        const body = await response.json().catch(() => null);
        setErrorMsg(body?.detail || 'Failed to save lab results');
        return;
      }
      setParsedRows([]);
      setFileName('');
      onSaved();
      onClose();
    } catch (error) {
      console.error('Commit failed:', error);
      setErrorMsg('Failed to save lab results');
    } finally {
      setCommitting(false);
    }
  };

  const handleClose = () => {
    setParsedRows([]);
    setFileName('');
    setErrorMsg(null);
    onClose();
  };

  return (
    <Dialog open={open} onClose={handleClose} maxWidth="md" fullWidth>
      <DialogTitle>Upload Lab Report</DialogTitle>
      <DialogContent>
        <Box sx={{ mb: 2 }}>
          <input ref={fileInputRef} type="file" accept=".csv,.pdf,.jpg,.jpeg,.png" onChange={handleFileSelect}
            style={{ display: 'none' }} />
          <Button variant="outlined" onClick={() => fileInputRef.current?.click()} disabled={uploading}>
            {uploading ? 'Parsing...' : 'Select CSV, PDF, or Image'}
          </Button>
          {fileName && <Typography variant="body2" sx={{ ml: 2, display: 'inline' }}>{fileName}</Typography>}
        </Box>

        {errorMsg && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {errorMsg}
          </Alert>
        )}

        {parsedRows.length > 0 && (
          <Box sx={{ mb: 1.5, display: 'flex', gap: 1 }}>
            <Chip size="small" color="success" label={`${parsedRows.filter(r => r.valid).length} ready to import`} />
            {parsedRows.some(r => !r.valid) && (
              <Chip size="small" color="warning" label={`${parsedRows.filter(r => !r.valid).length} skipped`} />
            )}
          </Box>
        )}

        {parsedRows.length > 0 && (
          <TableContainer component={Paper} elevation={0} sx={{ border: 1, borderColor: 'divider', maxHeight: 380 }}>
            <Table size="small" stickyHeader>
              <TableHead>
                <TableRow>
                  <TableCell>Status</TableCell>
                  <TableCell>Date</TableCell>
                  <TableCell>Test Type</TableCell>
                  <TableCell>Value</TableCell>
                  <TableCell>Unit</TableCell>
                  <TableCell>Notes</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {parsedRows.map((row, i) => (
                  <TableRow key={i} sx={{ bgcolor: row.valid ? 'inherit' : 'error.light' }}>
                    <TableCell>
                      {row.valid ? (
                        <Chip size="small" label="OK" color="success" />
                      ) : (
                        <Chip size="small" label="Error" color="error" />
                      )}
                    </TableCell>
                    <TableCell>{formatDate(row.test_date)}</TableCell>
                    <TableCell>{row.test_type}</TableCell>
                    <TableCell>{row.value}</TableCell>
                    <TableCell>{row.unit}</TableCell>
                    <TableCell>{row.notes || row.error}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </DialogContent>
      <DialogActions sx={{ px: 3, pb: 2.5 }}>
        <Button onClick={handleClose} disabled={committing}>Cancel</Button>
        <Button onClick={handleCommit} variant="contained"
          disabled={parsedRows.filter(r => r.valid).length === 0 || committing}>
          {committing ? <CircularProgress size={16} sx={{ mr: 1 }} /> : null}
          {committing ? 'Committing...' : `Commit ${parsedRows.filter(r => r.valid).length} Rows`}
        </Button>
      </DialogActions>
    </Dialog>
  );
};