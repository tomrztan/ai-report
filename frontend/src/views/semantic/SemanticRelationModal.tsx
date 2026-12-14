/** 表单关联关系新建 / 编辑弹窗（SC-15 / SC-16；三元组唯一） */
import { useEffect } from 'react';
import { Form, Input, Modal, Select, message } from 'antd';
import { createSemanticRelation, updateSemanticRelation } from '@/api/semantic';
import { notifyError } from '@/api/http';
import type { SemanticRelation, SemanticRelationType } from '@/types/semantic';
import { SEMANTIC_RELATION_TYPE_TEXT } from '@/utils/constants';

export interface SemanticRelationModalProps {
  open: boolean;
  /** 编辑目标；null 表示新建 */
  editing: SemanticRelation | null;
  onClose: () => void;
  onSaved: () => void;
}

interface RelationFormValues {
  source_form_no: string;
  target_form_no: string;
  rel_type: SemanticRelationType;
  rationale?: string;
}

const REL_TYPE_OPTIONS = Object.entries(SEMANTIC_RELATION_TYPE_TEXT).map(([value, label]) => ({
  value,
  label,
}));

export default function SemanticRelationModal({
  open,
  editing,
  onClose,
  onSaved,
}: SemanticRelationModalProps) {
  const [form] = Form.useForm<RelationFormValues>();

  useEffect(() => {
    if (open) {
      form.setFieldsValue({
        source_form_no: editing?.source_form_no ?? '',
        target_form_no: editing?.target_form_no ?? '',
        rel_type: editing?.rel_type,
        rationale: editing?.rationale ?? '',
      });
    }
  }, [open, editing, form]);

  const handleOk = () => {
    form
      .validateFields()
      .then(async (values: RelationFormValues) => {
        try {
          if (editing) {
            await updateSemanticRelation(editing.relation_id, values);
            message.success('关联关系已更新');
          } else {
            await createSemanticRelation(values);
            message.success('关联关系已创建（「已确认」后才会同步到图谱）');
          }
          onSaved();
        } catch (error) {
          notifyError(error);
        }
      })
      .catch(() => undefined);
  };

  return (
    <Modal
      title={editing ? '编辑关联关系' : '新建关联关系'}
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      okText="保存"
      cancelText="取消"
      destroyOnClose
      maskClosable={false}
    >
      <Form form={form} layout="vertical" preserve={false}>
        <Form.Item
          name="source_form_no"
          label="源表单号（source_form_no）"
          rules={[{ required: true, message: '请输入源表单号' }]}
          extra="如 C.1 / C.9 / D.1；源 → 目标 + 关系类型三元组唯一"
        >
          <Input placeholder="如 D.1" maxLength={50} />
        </Form.Item>
        <Form.Item
          name="target_form_no"
          label="目标表单号（target_form_no）"
          rules={[{ required: true, message: '请输入目标表单号' }]}
        >
          <Input placeholder="如 C.1" maxLength={50} />
        </Form.Item>
        <Form.Item
          name="rel_type"
          label="关系类型（rel_type）"
          rules={[{ required: true, message: '请选择关系类型' }]}
        >
          <Select options={REL_TYPE_OPTIONS} placeholder="选择关系类型" />
        </Form.Item>
        <Form.Item name="rationale" label="业务依据（rationale）">
          <Input.TextArea rows={2} placeholder="说明该关联的业务依据（可选）" maxLength={500} />
        </Form.Item>
      </Form>
    </Modal>
  );
}
