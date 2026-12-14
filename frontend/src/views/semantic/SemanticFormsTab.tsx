/** 表单语义与字段规则页签（SC-06~SC-13）：模板选择 + 表单场景/用途卡 + 字段规则面板 */
import { useState } from 'react';
import { Card, Empty } from 'antd';
import TemplateSelect from './TemplateSelect';
import FormProfileCard from './FormProfileCard';
import FieldRulesPanel from './FieldRulesPanel';
import styles from '../SemanticCoordinatePage.module.css';

export default function SemanticFormsTab() {
  const [templateId, setTemplateId] = useState<string | undefined>(undefined);

  return (
    <div className={styles.section}>
      <Card size="small" title="选择模板">
        <TemplateSelect
          value={templateId}
          onChange={(value) => setTemplateId(value)}
          placeholder="选择模板后维护其表单语义与字段规则"
        />
      </Card>
      {templateId ? (
        <>
          <FormProfileCard templateId={templateId} />
          <Card size="small" title="字段填写规则（SC-08~SC-13）">
            <FieldRulesPanel templateId={templateId} />
          </Card>
        </>
      ) : (
        <Empty description="请先在上方选择模板" style={{ padding: '32px 0' }} />
      )}
    </div>
  );
}
