/** 语义坐标系维护（契约 SC-01~SC-22）：领域语义条目 / 表单语义与字段规则 / 表单关联关系 / 嵌入与调试 */
import { Tabs } from 'antd';
import PageContainer from '@/components/common/PageContainer';
import SemanticTermsTab from './semantic/SemanticTermsTab';
import SemanticFormsTab from './semantic/SemanticFormsTab';
import SemanticRelationsTab from './semantic/SemanticRelationsTab';
import SemanticEmbedTab from './semantic/SemanticEmbedTab';

export default function SemanticCoordinatePage() {
  return (
    <PageContainer
      title="语义坐标系"
      description="领域术语解析 / 表单语义与字段填写规则 / 表单关联图谱 / 知识库嵌入与匹配调试（运行时链路只消费「已确认」条目）"
    >
      <Tabs
        defaultActiveKey="terms"
        items={[
          { key: 'terms', label: '领域语义条目', children: <SemanticTermsTab /> },
          { key: 'forms', label: '表单语义与字段规则', children: <SemanticFormsTab /> },
          { key: 'relations', label: '表单关联关系', children: <SemanticRelationsTab /> },
          { key: 'embed', label: '嵌入与调试', children: <SemanticEmbedTab /> },
        ]}
      />
    </PageContainer>
  );
}
