/**
 * recordGuards 防回归 fixture 校验（Q8 最小落地，node:assert，零测试框架依赖）。
 *
 * 执行方式：npm run test:guards（Node 22.6+ 类型剥离，recordGuards.ts 仅含
 * import type，剥离后零运行时依赖，可直接动态导入 .ts 源码校验真实实现）。
 *
 * fixture 口径对齐后端 app/services/confidence_service.py evaluate() 的真实
 * confidence_details 结构：
 * - evidence[] 条目主键为 field（L116），可选 evidence_state / field_confidence；
 * - extract_evidence：{verified_count, unverified_count, reextract_candidates}；
 * - pending_fields：{fields: [{key, label, reason}], count}。
 * 并覆盖旧数据（键缺失）/ 残缺结构（非对象元素、缺 field/key）兼容路径与
 * Q6 冲突键、计数守卫回归点。
 */
import assert from 'node:assert/strict';

const guardsUrl = new URL('../src/utils/recordGuards.ts', import.meta.url);
const {
  buildEvidenceIndex,
  buildPendingFields,
  buildExtractEvidenceSummary,
} = await import(guardsUrl);

let passed = 0;

/** 单用例执行器：打印用例名，断言失败即终止（exit 1） */
function testCase(name, fn) {
  fn();
  passed += 1;
  console.log(`  PASS ${name}`);
}

/* ------------------------------------------------------------------ */
/* 1. 真实后端 details 结构（QL-01 + QL-03 全键）                       */
/* ------------------------------------------------------------------ */

const realDetails = {
  confidence_score: 0.91,
  weights: { entity_recognition: 0.3, relation_extraction: 0.2, logic_consistency: 0.2, data_completeness: 0.3 },
  dimensions: { entity_recognition: 0.95, relation_extraction: 0.9, logic_consistency: 1, data_completeness: 0.8 },
  low_confidence_fields: ['contact_person'],
  missing_fields: [],
  relation_issues: [],
  logic_issues: [],
  type_error_count: 0,
  evidence: [
    {
      field: 'company_name',
      source: 'llm_verified',
      evidence: '用人单位名称：某机械加工有限公司',
      confidence: 0.9,
      evidence_state: 'verified',
      field_confidence: 0.9,
    },
    {
      field: 'contact_person',
      source: 'llm_unverified',
      evidence: '联系人：张三（资料存疑）',
      confidence: 0.75,
      evidence_state: 'unverified',
    },
    // no_evidence 兜底条目：source=llm 且无 evidence_state 键（只加键不删键口径）
    { field: 'fax', source: 'llm', confidence: 0.85 },
  ],
  computed_at: '2026-09-29T10:00:00Z',
  extract_evidence: {
    verified_count: 1,
    unverified_count: 1,
    reextract_candidates: ['contact_person'],
  },
  pending_fields: {
    fields: [
      { key: 'fax', label: '传真号码', reason: 'not_found' },
      { key: 'tech_service_address', reason: 'weak_signal' },
    ],
    count: 2,
  },
};

testCase('真实 details：buildEvidenceIndex 按 field 键建索引（Q1 契约键）', () => {
  const index = buildEvidenceIndex(realDetails);
  assert.equal(index.size, 3);
  assert.equal(index.get('company_name')?.evidence_state, 'verified');
  assert.equal(index.get('company_name')?.evidence, '用人单位名称：某机械加工有限公司');
  assert.equal(index.get('company_name')?.confidence, 0.9);
  assert.equal(index.get('contact_person')?.evidence_state, 'unverified');
  // no_evidence 条目：无 evidence_state 键 → null
  assert.equal(index.get('fax')?.evidence_state, null);
  assert.equal(index.get('fax')?.source, 'llm');
});

testCase('真实 details：buildPendingFields 收窄 label/reason（label 缺失回退 null）', () => {
  const fields = buildPendingFields(realDetails);
  assert.equal(fields.length, 2);
  assert.equal(fields[0]?.key, 'fax');
  assert.equal(fields[0]?.label, '传真号码');
  assert.equal(fields[0]?.reason, 'not_found');
  assert.equal(fields[1]?.key, 'tech_service_address');
  assert.equal(fields[1]?.label, null);
  assert.equal(fields[1]?.reason, 'weak_signal');
});

testCase('真实 details：buildExtractEvidenceSummary 统计与候选', () => {
  assert.deepStrictEqual(buildExtractEvidenceSummary(realDetails), {
    verified_count: 1,
    unverified_count: 1,
    reextract_candidates: ['contact_person'],
  });
});

/* ------------------------------------------------------------------ */
/* 2. Q1 回归：旧数据 key 键兼容 + 契约 field 键优先                    */
/* ------------------------------------------------------------------ */

testCase('Q1：field 与 key 双兼容（field 缺失时回退 key）', () => {
  const legacy = {
    evidence: [
      { key: 'legacy_field', source: 'rule', confidence: 1 },
      { field: 'contract_field', source: 'llm_verified', confidence: 0.9, evidence_state: 'verified' },
    ],
  };
  const index = buildEvidenceIndex(legacy);
  assert.equal(index.size, 2);
  assert.equal(index.get('legacy_field')?.source, 'rule');
  assert.equal(index.get('contract_field')?.evidence_state, 'verified');
});

testCase('Q1：field 优先于 key（两键并存时以契约键 field 为准）', () => {
  const index = buildEvidenceIndex({
    evidence: [{ field: 'contract', key: 'legacy', source: 'rule', confidence: 1 }],
  });
  assert.equal(index.size, 1);
  assert.ok(index.has('contract'));
  assert.equal(index.has('legacy'), false);
});

/* ------------------------------------------------------------------ */
/* 3. 残缺结构剔除（旧数据/坏元素零影响）                                */
/* ------------------------------------------------------------------ */

testCase('残缺 evidence：非对象元素与缺 field/key 条目剔除', () => {
  const index = buildEvidenceIndex({
    evidence: [null, 42, 'text', [], { source: 'llm' }, { field: '', key: '' }, { field: 'ok' }],
  });
  assert.equal(index.size, 1);
  assert.ok(index.has('ok'));
});

testCase('残缺 pending_fields：缺 key 条目剔除，reason 白名单外收窄为 null', () => {
  const fields = buildPendingFields({
    pending_fields: {
      fields: [{ reason: 'not_found' }, { key: 'a', reason: 'bogus_reason' }, { key: 'b' }],
      count: 3,
    },
  });
  assert.equal(fields.length, 2);
  assert.equal(fields[0]?.key, 'a');
  assert.equal(fields[0]?.reason, null);
  assert.equal(fields[1]?.key, 'b');
});

testCase('空 pending_fields（count 0 / fields 空）返回空数组', () => {
  assert.deepEqual(buildPendingFields({ pending_fields: { fields: [], count: 0 } }), []);
});

/* ------------------------------------------------------------------ */
/* 4. 旧数据（QL-01/03 键整体缺失）零影响                               */
/* ------------------------------------------------------------------ */

testCase('旧数据：confidence_details 无 QL 新键 → 空索引 / 空数组 / null', () => {
  const legacyDetails = { confidence_score: 0.9, low_confidence_fields: [], missing_fields: [] };
  assert.equal(buildEvidenceIndex(legacyDetails).size, 0);
  assert.deepEqual(buildPendingFields(legacyDetails), []);
  assert.equal(buildExtractEvidenceSummary(legacyDetails), null);
});

testCase('非法 details（null / 数组 / 标量）全部安全降级', () => {
  for (const bad of [null, undefined, 42, 'text', [], true]) {
    assert.equal(buildEvidenceIndex(bad).size, 0, `evidenceIndex(${String(bad)})`);
    assert.deepEqual(buildPendingFields(bad), [], `pendingFields(${String(bad)})`);
    assert.equal(buildExtractEvidenceSummary(bad), null, `extractSummary(${String(bad)})`);
  }
});

/* ------------------------------------------------------------------ */
/* 5. Q6 回归：冲突键保留首条 + 计数守卫                                */
/* ------------------------------------------------------------------ */

testCase('Q6：同字段重复证据条目保留首条（不后者覆盖）', () => {
  const index = buildEvidenceIndex({
    evidence: [
      { field: 'dup', source: 'llm_verified', confidence: 0.9, evidence_state: 'verified' },
      { field: 'dup', source: 'llm_unverified', confidence: 0.5, evidence_state: 'unverified' },
    ],
  });
  assert.equal(index.size, 1);
  assert.equal(index.get('dup')?.confidence, 0.9);
  assert.equal(index.get('dup')?.evidence_state, 'verified');
});

/** 以完整 details 形态调用（buildExtractEvidenceSummary 读 details.extract_evidence 键） */
const summaryOf = (extractEvidence) => buildExtractEvidenceSummary({ extract_evidence: extractEvidence });

testCase('Q6：负数计数 → 摘要整体判 null（不落负值进 UI）', () => {
  assert.equal(summaryOf({ verified_count: -1 }), null);
  assert.equal(summaryOf({ unverified_count: -3, reextract_candidates: ['a'] })?.verified_count, 0);
  assert.equal(summaryOf({ unverified_count: -3, reextract_candidates: ['a'] })?.unverified_count, 0);
});

testCase('Q6：非整数计数（浮点/字符串）按缺失处理', () => {
  // 浮点计数：全键缺失 → 摘要整体判 null
  assert.equal(summaryOf({ verified_count: 1.5 }), null);
  // 字符串数字不作为计数依据：无其他合法键时整体判 null；有候选时计数回退 0
  assert.equal(summaryOf({ verified_count: '2' }), null);
  assert.equal(summaryOf({ verified_count: '2', reextract_candidates: ['a'] })?.verified_count, 0);
  // 显式整数 0 合法
  assert.equal(summaryOf({ verified_count: 0 })?.verified_count, 0);
});

testCase('Q6：candidates 非法元素剔除，摘要其余键仍成立', () => {
  // asString 既有口径：数字/布尔元素字符串化保留，null/对象/嵌套结构剔除
  assert.deepStrictEqual(
    summaryOf({ verified_count: 2, unverified_count: 0, reextract_candidates: ['a', 7, null, 'b'] }),
    { verified_count: 2, unverified_count: 0, reextract_candidates: ['a', '7', 'b'] },
  );
});

/* ------------------------------------------------------------------ */

console.log(`\nrecordGuards fixture 校验：${passed} 用例全部通过`);
