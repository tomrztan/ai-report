/** 机构资质页（SP-01/02/03）：机构资质 / 人员资质 / 技术服务记录（三组面板切换） */
import { useState } from 'react';
import { Card, Select, Tag } from 'antd';
import { SafetyCertificateOutlined } from '@ant-design/icons';
import PageContainer from '@/components/common/PageContainer';
import OrgCredentialsPanel from './agency/OrgCredentialsPanel';
import PersonnelPanel from './agency/PersonnelPanel';
import ServiceRecordsPanel from './agency/ServiceRecordsPanel';

type AgencyTab = 'org' | 'personnel' | 'records';

export default function AgenciesPage() {
  const [tab, setTab] = useState<AgencyTab>('org');

  return (
    <PageContainer
      title="机构资质"
      description="机构资质 / 人员资质 / 技术服务记录（SP-01/02/03）"
      extra={
        <Tag bordered={false} color="red" icon={<SafetyCertificateOutlined />}>
          资质失效将阻断报告签发与归档登记（40903）
        </Tag>
      }
    >
      <Card size="small" styles={{ body: { padding: 16 } }}>
        <Select
          value={tab}
          style={{ minWidth: 220 }}
          options={[
            { value: 'org', label: '机构资质（SP-01）' },
            { value: 'personnel', label: '人员资质（SP-02）' },
            { value: 'records', label: '服务记录（SP-03）' },
          ]}
          onChange={(value) => setTab(value as AgencyTab)}
        />
      </Card>

      <div style={{ marginTop: 12 }}>
        {tab === 'org' ? <OrgCredentialsPanel /> : null}
        {tab === 'personnel' ? <PersonnelPanel /> : null}
        {tab === 'records' ? <ServiceRecordsPanel /> : null}
      </div>
    </PageContainer>
  );
}
