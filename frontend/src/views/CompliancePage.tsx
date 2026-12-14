/** 合规检查页（GC-01/02/03/04）：检查发起与记录 / 归档清单核对 / 合规报告生成下载 */
import { useState } from 'react';
import { Card, Select, Tag } from 'antd';
import { CheckCircleOutlined } from '@ant-design/icons';
import PageContainer from '@/components/common/PageContainer';
import CheckRecordsPanel from './compliance/CheckRecordsPanel';
import ArchiveChecklistPanel from './compliance/ArchiveChecklistPanel';
import ComplianceReportPanel from './compliance/ComplianceReportPanel';
import styles from './CompliancePage.module.css';

type ComplianceTab = 'checks' | 'checklist' | 'reports';

export default function CompliancePage() {
  const [tab, setTab] = useState<ComplianceTab>('checks');

  return (
    <PageContainer
      title="合规检查"
      description="报告内容 / 签名盖章 / 归档资料检查与合规报告（GC-01~04）"
      extra={
        <Tag bordered={false} color="geekblue" icon={<CheckCircleOutlined />}>
          归档清单无启用项时 GC-03 返回 42203
        </Tag>
      }
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Select
          value={tab}
          style={{ minWidth: 260 }}
          options={[
            { value: 'checks', label: '检查记录与发起（GC-01/02/03）' },
            { value: 'checklist', label: '归档清单核对（GC-03）' },
            { value: 'reports', label: '合规报告（GC-04）' },
          ]}
          onChange={(value) => setTab(value as ComplianceTab)}
        />
      </Card>

      <div className={styles.stack}>
        {tab === 'checks' ? <CheckRecordsPanel /> : null}
        {tab === 'checklist' ? <ArchiveChecklistPanel /> : null}
        {tab === 'reports' ? <ComplianceReportPanel /> : null}
      </div>
    </PageContainer>
  );
}
