# -*- coding: utf-8 -*-
"""内置职业接触限值参考数据（DR-05 / AI-05，``source_type='builtin'``）。

数据来源（首批，覆盖常见危害因素约 60 项 × 各体系）：
- GBZ 2.1—2019《工作场所有害因素职业接触限值 第 1 部分：化学有害因素》/ 第 2 部分：物理因素；
- NIOSH REL（Pocket Guide to Chemical Hazards）；
- OSHA PEL（29 CFR 1910.1000 Table Z-1）；
- ACGIH TLV（2023 版参考值）；
- EN 689 / EN 482（欧盟职业暴露评估参考限值）。

约定（契约 §5）：
- 同一物质按 ``standard_system`` 各取一行形成对照；
- ``limit_value`` 为**换算后数值**（统一 mg/m3 便于对比），``limit_text`` 保留**原文表述**（如 ``1 ppm``），
  换算系数记录于 ``limit_note``；
- 幂等键：``UNIQUE(standard_system, standard_no, substance_name, limit_type, version)``。

数据仅用于系统内对比与评价辅助，正式报告以现行有效标准原文为准。
"""

from __future__ import annotations

from typing import Any

MOLAR_VOLUME = 24.45

GBZ_NO = "GBZ 2.1—2019"
NIOSH_NO = "NIOSH Pocket Guide"
OSHA_NO = "29 CFR 1910.1000 Z-1"
ACGIH_NO = "ACGIH TLV 2023"
EN_NO = "EN 689/EN 482"

GBZ_VERSION = "v2019"
OTHER_VERSION = "v2024"


def _mgm3(value: float) -> dict[str, Any]:
    return {"limit_value": value, "limit_unit": "mg/m3", "limit_text": f"{value} mg/m3"}


def _ppm(value: float, molar: float, *, system: str) -> dict[str, Any]:
    """原文 ppm + 换算 mg/m3（25℃、1 atm）。"""
    converted = round(value * molar / MOLAR_VOLUME, 3)
    return {
        "limit_value": converted,
        "limit_unit": "mg/m3",
        "limit_text": f"{value} ppm",
        "limit_note": f"原文以 ppm 计，按 25℃、1 atm 换算（{system}，系数 {round(molar / MOLAR_VOLUME, 3)}）",
    }


def builtin_standard_limits() -> list[dict[str, Any]]:
    """构造内置限值行（每行字段与 ``standard_limits`` 表对齐）。"""
    rows: list[dict[str, Any]] = []

    def add(
        *,
        substance: str,
        substance_en: str,
        cas_no: str,
        category: str,
        system: str,
        standard_no: str,
        limit_type: str,
        limit: dict[str, Any],
        version: str,
        note: str = "",
        effective_date: str = "2019-01-01",
    ) -> None:
        payload: dict[str, Any] = {
            "standard_system": system,
            "standard_no": standard_no,
            "substance_name": substance,
            "substance_name_en": substance_en,
            "cas_no": cas_no,
            "hazard_category": category,
            "limit_type": limit_type,
            "limit_value": limit.get("limit_value"),
            "limit_unit": limit.get("limit_unit"),
            "limit_text": limit.get("limit_text"),
            "limit_note": "；".join(part for part in (limit.get("limit_note"), note) if part) or None,
            "version": version,
            "effective_date": effective_date,
            "source_type": "builtin",
            "created_by": "seed",
        }
        rows.append(payload)

    # ---------------------------------------------------------------- 化学毒物（GBZ PC-TWA / PC-STEL 与国际对照）
    chemicals: list[tuple[str, str, str, float, dict[str, dict[str, Any]]]] = [
        # (中文名, 英文名, CAS, 摩尔质量, 各体系限值)
        ("苯", "Benzene", "71-43-2", 78.11, {
            "gbz_twa": _mgm3(6), "gbz_stel": _mgm3(10),
            "niosh_twa": _ppm(0.1, 78.11, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(1, 78.11, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(0.5, 78.11, system="ACGIH TLV-TWA"),
            "en_twa": _ppm(0.2, 78.11, system="EN 689 参考值"),
        }),
        ("甲苯", "Toluene", "108-88-3", 92.14, {
            "gbz_twa": _mgm3(50), "gbz_stel": _mgm3(100),
            "niosh_twa": _ppm(20, 92.14, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(200, 92.14, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(20, 92.14, system="ACGIH TLV-TWA"),
        }),
        ("二甲苯", "Xylene", "1330-20-7", 106.16, {
            "gbz_twa": _mgm3(50), "gbz_stel": _mgm3(100),
            "niosh_twa": _ppm(100, 106.16, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(100, 106.16, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(20, 106.16, system="ACGIH TLV-TWA"),
        }),
        ("一氧化碳", "Carbon monoxide", "630-08-0", 28.01, {
            "gbz_twa": _mgm3(20), "gbz_stel": _mgm3(30),
            "niosh_twa": _ppm(35, 28.01, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(50, 28.01, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(25, 28.01, system="ACGIH TLV-TWA"),
        }),
        ("硫化氢", "Hydrogen sulfide", "7783-06-4", 34.08, {
            "gbz_mac": _mgm3(10),
            "niosh_twa": _ppm(10, 34.08, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(20, 34.08, system="OSHA PEL-C"),
            "acgih_twa": _ppm(1, 34.08, system="ACGIH TLV-TWA"),
        }),
        ("二氧化硫", "Sulfur dioxide", "7446-09-5", 64.07, {
            "gbz_twa": _mgm3(5), "gbz_stel": _mgm3(10),
            "niosh_twa": _ppm(2, 64.07, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(5, 64.07, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(0.25, 64.07, system="ACGIH TLV-TWA"),
        }),
        ("氨", "Ammonia", "7664-41-7", 17.03, {
            "gbz_twa": _mgm3(20), "gbz_stel": _mgm3(30),
            "niosh_twa": _ppm(25, 17.03, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(50, 17.03, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(25, 17.03, system="ACGIH TLV-TWA"),
        }),
        ("甲醛", "Formaldehyde", "50-00-0", 30.03, {
            "gbz_mac": _mgm3(0.5),
            "niosh_twa": _ppm(0.016, 30.03, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(0.75, 30.03, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(0.1, 30.03, system="ACGIH TLV-C"),
        }),
        ("甲醇", "Methanol", "67-56-1", 32.04, {
            "gbz_twa": _mgm3(25), "gbz_stel": _mgm3(50),
            "niosh_twa": _ppm(200, 32.04, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(200, 32.04, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(200, 32.04, system="ACGIH TLV-TWA"),
        }),
        ("丙酮", "Acetone", "67-64-1", 58.08, {
            "gbz_twa": _mgm3(300), "gbz_stel": _mgm3(450),
            "niosh_twa": _ppm(250, 58.08, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(1000, 58.08, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(250, 58.08, system="ACGIH TLV-TWA"),
        }),
        ("氯乙烯", "Vinyl chloride", "75-01-4", 62.50, {
            "gbz_twa": _mgm3(10),
            "niosh_twa": _ppm(1, 62.50, system="NIOSH REL-C"),
            "osha_twa": _ppm(1, 62.50, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(1, 62.50, system="ACGIH TLV-TWA"),
        }),
        ("三氯乙烯", "Trichloroethylene", "79-01-6", 131.39, {
            "gbz_twa": _mgm3(30),
            "niosh_twa": _ppm(10, 131.39, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(100, 131.39, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(10, 131.39, system="ACGIH TLV-TWA"),
        }),
        ("臭氧", "Ozone", "10028-15-6", 48.00, {
            "gbz_mac": _mgm3(0.3),
            "niosh_twa": _ppm(0.1, 48.00, system="NIOSH REL-C"),
            "osha_twa": _ppm(0.1, 48.00, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(0.05, 48.00, system="ACGIH TLV-TWA"),
        }),
        ("氮氧化物（以 NO2 计）", "Nitrogen dioxide", "10102-44-0", 46.01, {
            "gbz_twa": _mgm3(5), "gbz_stel": _mgm3(10),
            "niosh_twa": _ppm(1, 46.01, system="NIOSH REL-STEL"),
            "osha_twa": _ppm(5, 46.01, system="OSHA PEL-C"),
            "acgih_twa": _ppm(0.2, 46.01, system="ACGIH TLV-TWA"),
        }),
        ("氯化氢", "Hydrogen chloride", "7647-01-0", 36.46, {
            "gbz_mac": _mgm3(7.5),
            "niosh_twa": _ppm(2, 36.46, system="NIOSH REL-C"),
            "osha_twa": _ppm(5, 36.46, system="OSHA PEL-C"),
            "acgih_twa": _ppm(1, 36.46, system="ACGIH TLV-C"),
        }),
        ("氰化氢（以 CN 计）", "Hydrogen cyanide", "74-90-8", 27.03, {
            "gbz_mac": _mgm3(1),
            "niosh_twa": _ppm(4.7, 27.03, system="NIOSH REL-C"),
            "osha_twa": _ppm(10, 27.03, system="OSHA PEL-TWA"),
        }),
        ("硫酸（按 H2SO4 计）", "Sulfuric acid", "7664-93-9", 98.08, {
            "gbz_twa": _mgm3(1), "gbz_stel": _mgm3(2),
            "osha_twa": _mgm3(1),
            "acgih_twa": {"limit_value": 0.2, "limit_unit": "mg/m3", "limit_text": "0.2 mg/m3",
                          "limit_note": "呼吸性硫酸雾（TLV-TWA）"},
        }),
        ("氢氧化钠", "Sodium hydroxide", "1310-73-2", 40.00, {
            "gbz_mac": _mgm3(2),
            "osha_twa": _mgm3(2),
            "acgih_twa": {"limit_value": 2, "limit_unit": "mg/m3", "limit_text": "2 mg/m3",
                          "limit_note": "TLV-C"},
        }),
        ("环己酮", "Cyclohexanone", "108-94-1", 98.15, {
            "gbz_twa": _mgm3(50),
            "niosh_twa": _ppm(25, 98.15, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(50, 98.15, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(20, 98.15, system="ACGIH TLV-TWA"),
        }),
        ("乙酸乙酯", "Ethyl acetate", "141-78-6", 88.11, {
            "gbz_twa": _mgm3(200),
            "niosh_twa": _ppm(400, 88.11, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(400, 88.11, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(400, 88.11, system="ACGIH TLV-TWA"),
        }),
        ("正己烷", "n-Hexane", "110-54-3", 86.18, {
            "gbz_twa": _mgm3(100), "gbz_stel": _mgm3(180),
            "niosh_twa": _ppm(50, 86.18, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(500, 86.18, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(50, 86.18, system="ACGIH TLV-TWA"),
        }),
        ("二氯乙烷（1,2-）", "1,2-Dichloroethane", "107-06-2", 98.96, {
            "gbz_twa": _mgm3(7),
            "niosh_twa": _ppm(1, 98.96, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(50, 98.96, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(10, 98.96, system="ACGIH TLV-TWA"),
        }),
        ("四氯化碳", "Carbon tetrachloride", "56-23-5", 153.82, {
            "gbz_twa": _mgm3(15), "gbz_stel": _mgm3(25),
            "niosh_twa": _ppm(2, 153.82, system="NIOSH REL-STEL"),
            "osha_twa": _ppm(10, 153.82, system="OSHA PEL-TWA"),
            "acgih_twa": _ppm(5, 153.82, system="ACGIH TLV-TWA"),
        }),
        ("氯", "Chlorine", "7782-50-5", 70.90, {
            "gbz_mac": _mgm3(1),
            "niosh_twa": _ppm(0.5, 70.90, system="NIOSH REL-C"),
            "osha_twa": _ppm(1, 70.90, system="OSHA PEL-C"),
            "acgih_twa": _ppm(0.2, 70.90, system="ACGIH TLV-TWA"),
        }),
        ("乙醇", "Ethanol", "64-17-5", 46.07, {
            "gbz_twa": _mgm3(1900), "gbz_stel": _mgm3(3000),
            "niosh_twa": _ppm(1000, 46.07, system="NIOSH REL-TWA"),
            "osha_twa": _ppm(1000, 46.07, system="OSHA PEL-TWA"),
            "acgih_twa": _mgm3(1880),
        }),
    ]
    for substance, en_name, cas, molar, items in chemicals:
        mapping = {
            "gbz_twa": ("GBZ", GBZ_NO, "TWA", GBZ_VERSION),
            "gbz_stel": ("GBZ", GBZ_NO, "STEL", GBZ_VERSION),
            "gbz_mac": ("GBZ", GBZ_NO, "MAC", GBZ_VERSION),
            "niosh_twa": ("NIOSH", NIOSH_NO, "TWA", OTHER_VERSION),
            "osha_twa": ("OSHA", OSHA_NO, "TWA", OTHER_VERSION),
            "acgih_twa": ("ACGIH", ACGIH_NO, "TWA", OTHER_VERSION),
            "en_twa": ("EN", EN_NO, "TWA", OTHER_VERSION),
        }
        for key, value in items.items():
            system, standard_no, limit_type, version = mapping[key]
            add(substance=substance, substance_en=en_name, cas_no=cas, category="chemical",
                system=system, standard_no=standard_no, limit_type=limit_type, limit=value,
                version=version, effective_date="2019-01-01" if system == "GBZ" else "2024-01-01")

    # ---------------------------------------------------------------- 粉尘（GBZ 表 2：总尘/呼尘 + EN 呼尘参考）
    # 说明：总尘与呼尘同为 PC-TWA，但为两条对照数据；呼尘行使用 limit_type=OTHER
    # 以满足幂等键 UNIQUE(system, standard_no, substance_name, limit_type, version)。
    dusts: list[tuple[str, str, str, float, float]] = [
        # (名称, 英文名, CAS/编号, 总尘 PC-TWA, 呼尘 PC-TWA（0 表示该粉尘不区分呼尘）)
        ("矽尘（游离 SiO2 含量 10%~50%）", "Silica dust", "14808-60-7", 1, 0.7),
        ("矽尘（游离 SiO2 含量 50%~80%）", "Silica dust", "14808-60-7", 0.7, 0.7),
        ("矽尘（游离 SiO2 含量 80% 以上）", "Silica dust", "14808-60-7", 0.5, 0.5),
        ("煤尘（游离 SiO2 <10%）", "Coal dust", "0069", 4, 2.5),
        ("水泥粉尘（游离 SiO2 <10%）", "Cement dust", "0068", 4, 1.5),
        ("电焊烟尘", "Welding fume", "0067", 4, 0),
        ("砂轮磨尘", "Grinding dust", "0066", 8, 0),
        ("其他粉尘（游离 SiO2 <10%）", "Particulates not otherwise regulated", "0065", 8, 0),
        ("铝合金粉尘", "Aluminium alloy dust", "0064", 6, 0),
        ("木粉尘", "Wood dust", "0063", 3, 0),
        ("滑石粉尘（游离 SiO2 <10%）", "Talc dust", "0062", 3, 1),
        ("石膏粉尘", "Gypsum dust", "0061", 8, 4),
        ("石灰石粉尘", "Limestone dust", "0060", 8, 4),
        ("萤石混合粉尘（游离 SiO2 >20%）", "Fluorspar mixed dust", "0059", 2, 0),
        ("白云石粉尘", "Dolomite dust", "0058", 8, 4),
    ]
    for name, en_name, cas, total, respirable in dusts:
        add(substance=name, substance_en=en_name, cas_no=cas, category="dust",
            system="GBZ", standard_no=GBZ_NO, limit_type="TWA",
            limit={"limit_value": total, "limit_unit": "mg/m3",
                   "limit_text": f"总尘 {total} mg/m3",
                   "limit_note": "GBZ 2.1—2019 表 2（总尘）"},
            version=GBZ_VERSION, effective_date="2019-01-01")
        if respirable:
            add(substance=name, substance_en=en_name, cas_no=cas, category="dust",
                system="GBZ", standard_no=GBZ_NO, limit_type="OTHER",
                limit={"limit_value": respirable, "limit_unit": "mg/m3",
                       "limit_text": f"呼尘 {respirable} mg/m3",
                       "limit_note": "GBZ 2.1—2019 表 2（呼尘，同为 PC-TWA 口径）"},
                version=GBZ_VERSION, effective_date="2019-01-01")
        # EN 参考（呼吸性粉尘通用参考值）
        add(substance=name, substance_en=en_name, cas_no=cas, category="dust",
            system="EN", standard_no=EN_NO, limit_type="TWA",
            limit={"limit_value": 1.25, "limit_unit": "mg/m3", "limit_text": "1.25 mg/m3 (respirable)",
                   "limit_note": "EN 481 呼吸性粉尘通用参考值"},
            version=OTHER_VERSION, effective_date="2024-01-01")

    # NIOSH / OSHA 结晶粉尘参考
    add(substance="矽尘（呼吸性结晶二氧化硅）", substance_en="Respirable crystalline silica",
        cas_no="14808-60-7", category="dust", system="OSHA", standard_no="29 CFR 1910.1053",
        limit_type="TWA",
        limit={"limit_value": 0.05, "limit_unit": "mg/m3", "limit_text": "50 µg/m3 (respirable)",
               "limit_note": "29 CFR 1910.1053 呼吸性结晶二氧化硅 PEL"},
        version=OTHER_VERSION, effective_date="2024-01-01")
    add(substance="矽尘（呼吸性结晶二氧化硅）", substance_en="Respirable crystalline silica",
        cas_no="14808-60-7", category="dust", system="NIOSH", standard_no=NIOSH_NO,
        limit_type="TWA",
        limit={"limit_value": 0.05, "limit_unit": "mg/m3", "limit_text": "0.05 mg/m3 (respirable)",
               "limit_note": "NIOSH REL，建议尽量低于该值"},
        version=OTHER_VERSION, effective_date="2024-01-01")

    # ---------------------------------------------------------------- 物理因素（噪声 / 高温 / 振动）
    add(substance="噪声（8h 等效声级）", substance_en="Noise (8h LAeq)", cas_no="",
        category="physical", system="GBZ", standard_no="GBZ 2.2—2007", limit_type="OTHER",
        limit={"limit_value": 85, "limit_unit": "dB(A)", "limit_text": "85 dB(A)（8h 等效声级）",
               "limit_note": "GBZ 2.2—2007 表 1；超标需配戴护听器并做听力监护"},
        version="v2007", effective_date="2007-01-01")
    add(substance="噪声（8h 等效声级）", substance_en="Noise (8h TWA)", cas_no="",
        category="physical", system="OSHA", standard_no="29 CFR 1910.95", limit_type="OTHER",
        limit={"limit_value": 90, "limit_unit": "dB(A)", "limit_text": "90 dB(A) (TWA, 5 dB exchange)",
               "limit_note": "OSHA PEL（5dB 换算率），行动级 85 dB(A)"},
        version=OTHER_VERSION, effective_date="2024-01-01")
    add(substance="噪声（8h 等效声级）", substance_en="Noise (8h LAeq)", cas_no="",
        category="physical", system="NIOSH", standard_no="NIOSH REL 98-126", limit_type="OTHER",
        limit={"limit_value": 85, "limit_unit": "dB(A)", "limit_text": "85 dB(A) (TWA, 3 dB exchange)",
               "limit_note": "NIOSH REL（3dB 换算率）"},
        version=OTHER_VERSION, effective_date="2024-01-01")
    add(substance="噪声（8h 等效声级）", substance_en="Noise (8h LAeq)", cas_no="",
        category="physical", system="ACGIH", standard_no=ACGIH_NO, limit_type="OTHER",
        limit={"limit_value": 85, "limit_unit": "dB(A)", "limit_text": "85 dB(A) (LAeq,8h)",
               "limit_note": "ACGIH TLV（3dB 换算率），峰值 140 dB(C)"},
        version=OTHER_VERSION, effective_date="2024-01-01")
    add(substance="噪声（8h 等效声级）", substance_en="Noise (8h LAeq)", cas_no="",
        category="physical", system="EN", standard_no="EN 689/2003/10/EC", limit_type="OTHER",
        limit={"limit_value": 85, "limit_unit": "dB(A)", "limit_text": "85 dB(A)（下限值 80，上限值 87）",
               "limit_note": "EU 指令 2003/10/EC 日暴露限值"},
        version=OTHER_VERSION, effective_date="2024-01-01")
    add(substance="高温（WBGT 指数）", substance_en="Heat stress (WBGT)", cas_no="",
        category="physical", system="GBZ", standard_no="GBZ 2.2—2007", limit_type="OTHER",
        limit={"limit_value": 33, "limit_unit": "℃", "limit_text": "WBGT ≤33 ℃（体力劳动强度 III 级）",
               "limit_note": "接触时间率 100% 时；随劳动强度与接触时间率调整"},
        version="v2007", effective_date="2007-01-01")
    add(substance="手传振动（4h 等能量频率计权振动加速度）", substance_en="Hand-arm vibration",
        cas_no="", category="physical", system="GBZ", standard_no="GBZ 2.2—2007", limit_type="OTHER",
        limit={"limit_value": 5, "limit_unit": "m/s2", "limit_text": "5 m/s2（4h 等能量频率计权）",
               "limit_note": "GBZ 2.2—2007 手传振动限值"},
        version="v2007", effective_date="2007-01-01")
    add(substance="工频电场", substance_en="Power frequency electric field", cas_no="",
        category="physical", system="GBZ", standard_no="GBZ 2.2—2007", limit_type="OTHER",
        limit={"limit_value": 5, "limit_unit": "kV/m", "limit_text": "5 kV/m（8h）",
               "limit_note": "GBZ 2.2—2007 工频电场职业接触限值"},
        version="v2007", effective_date="2007-01-01")

    # ---------------------------------------------------------------- 生物因素 / 其他
    add(substance="布鲁氏菌（动物接触）", substance_en="Brucella", cas_no="",
        category="biological", system="GBZ", standard_no="GBZ 2.1—2019", limit_type="OTHER",
        limit={"limit_value": None, "limit_unit": None, "limit_text": "不设数值限值（生物因素）",
               "limit_note": "按 GBZ 2.1—2019 生物因素条款执行防护"},
        version=GBZ_VERSION, effective_date="2019-01-01")
    add(substance="汽油", substance_en="Gasoline", cas_no="86290-81-5", category="chemical",
        system="GBZ", standard_no=GBZ_NO, limit_type="TWA",
        limit={"limit_value": 300, "limit_unit": "mg/m3", "limit_text": "300 mg/m3",
               "limit_note": "PC-TWA；皮"},
        version=GBZ_VERSION, effective_date="2019-01-01")
    add(substance="汽油", substance_en="Gasoline", cas_no="86290-81-5", category="chemical",
        system="NIOSH", standard_no=NIOSH_NO, limit_type="TWA",
        limit=_ppm(300, 95.00, system="NIOSH REL-TWA"),
        version=OTHER_VERSION, effective_date="2024-01-01")

    return rows


def archive_checklist_items() -> list[dict[str, Any]]:
    """GBZ 331—2024 5.2.10 归档资料清单（12 项，ARC-01~ARC-12）。"""
    from seeds.archive_checklist import BUILTIN_ARCHIVE_CHECKLIST

    return list(BUILTIN_ARCHIVE_CHECKLIST)
