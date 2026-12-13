"""地名のデータ（static なしの app/geo/places.tsv.gz）を GeoNames（CC BY 4.0）から作る。開発用（配る ZIP には入れない）。

  build\\geonames に cities1000.zip を展開した cities1000.txt と admin1CodesASCII.txt を置いて：
  python app\\make_places.py

日本はすべての市区町村（人口 1000 以上）、ほかの国は人口 5000 以上の町。名前は日本語があれば日本語。"""
import gzip
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(BASE), 'build', 'geonames')
OUT = os.path.join(BASE, 'geo', 'places.tsv.gz')

PREF = {'Hokkaido': '北海道', 'Aomori': '青森県', 'Iwate': '岩手県', 'Miyagi': '宮城県', 'Akita': '秋田県', 'Yamagata': '山形県',
        'Fukushima': '福島県', 'Ibaraki': '茨城県', 'Tochigi': '栃木県', 'Gunma': '群馬県', 'Saitama': '埼玉県', 'Chiba': '千葉県',
        'Tokyo': '東京都', 'Kanagawa': '神奈川県', 'Niigata': '新潟県', 'Toyama': '富山県', 'Ishikawa': '石川県', 'Fukui': '福井県',
        'Yamanashi': '山梨県', 'Nagano': '長野県', 'Gifu': '岐阜県', 'Shizuoka': '静岡県', 'Aichi': '愛知県', 'Mie': '三重県',
        'Shiga': '滋賀県', 'Kyoto': '京都府', 'Osaka': '大阪府', 'Hyogo': '兵庫県', 'Nara': '奈良県', 'Wakayama': '和歌山県',
        'Tottori': '鳥取県', 'Shimane': '島根県', 'Okayama': '岡山県', 'Hiroshima': '広島県', 'Yamaguchi': '山口県',
        'Tokushima': '徳島県', 'Kagawa': '香川県', 'Ehime': '愛媛県', 'Kochi': '高知県', 'Fukuoka': '福岡県', 'Saga': '佐賀県',
        'Nagasaki': '長崎県', 'Kumamoto': '熊本県', 'Oita': '大分県', 'Miyazaki': '宮崎県', 'Kagoshima': '鹿児島県', 'Okinawa': '沖縄県'}
COUNTRY = {'US': 'アメリカ', 'KR': '韓国', 'TW': '台湾', 'CN': '中国', 'HK': '香港', 'MO': 'マカオ', 'TH': 'タイ', 'VN': 'ベトナム',
           'SG': 'シンガポール', 'MY': 'マレーシア', 'ID': 'インドネシア', 'PH': 'フィリピン', 'IN': 'インド', 'KH': 'カンボジア',
           'GB': 'イギリス', 'FR': 'フランス', 'DE': 'ドイツ', 'IT': 'イタリア', 'ES': 'スペイン', 'PT': 'ポルトガル', 'NL': 'オランダ',
           'BE': 'ベルギー', 'CH': 'スイス', 'AT': 'オーストリア', 'CZ': 'チェコ', 'HU': 'ハンガリー', 'PL': 'ポーランド',
           'SE': 'スウェーデン', 'NO': 'ノルウェー', 'FI': 'フィンランド', 'DK': 'デンマーク', 'IS': 'アイスランド', 'IE': 'アイルランド',
           'GR': 'ギリシャ', 'TR': 'トルコ', 'RU': 'ロシア', 'EG': 'エジプト', 'AE': 'アラブ首長国連邦', 'AU': 'オーストラリア',
           'NZ': 'ニュージーランド', 'CA': 'カナダ', 'MX': 'メキシコ', 'BR': 'ブラジル', 'AR': 'アルゼンチン', 'PE': 'ペルー',
           'GU': 'グアム', 'MP': '北マリアナ諸島', 'MN': 'モンゴル', 'NP': 'ネパール', 'LK': 'スリランカ', 'MV': 'モルディブ',
           'HR': 'クロアチア', 'MA': 'モロッコ', 'ZA': '南アフリカ', 'KE': 'ケニア', 'FJ': 'フィジー', 'PF': 'フランス領ポリネシア',
           'LA': 'ラオス', 'MM': 'ミャンマー', 'BT': 'ブータン', 'IL': 'イスラエル', 'JO': 'ヨルダン', 'QA': 'カタール'}
KANA = re.compile(r'[぀-ヿ]')
JA = re.compile(r'^[぀-ヿ一-鿿々ヶー・]+$')


def sjis(s):
    try:
        s.encode('cp932')   # 簡体字（东 など）を外す
        return True
    except UnicodeEncodeError:
        return False


def ja_name(alts, jp):
    cands = [a.strip() for a in alts.split(',') if JA.match(a.strip()) and sjis(a.strip())]
    if not cands:
        return ''
    if jp:
        for suf in ('区', '市', '町', '村'):
            c = [a for a in cands if a.endswith(suf)]
            if c:
                return min(c, key=len)
        return min(cands, key=len)
    c = [a for a in cands if KANA.search(a)]   # 外国はカタカナのもの（漢字だけだと中国語のことが多い）
    return min(c, key=len) if c else ''


def main():
    adm = {}
    with open(os.path.join(SRC, 'admin1CodesASCII.txt'), encoding='utf-8') as f:
        for line in f:
            code, name, ascii_name, _ = line.rstrip('\n').split('\t')
            adm[code] = ascii_name
    rows = []
    with open(os.path.join(SRC, 'cities1000.txt'), encoding='utf-8') as f:
        for line in f:
            c = line.rstrip('\n').split('\t')
            name, ascii_name, alts, lat, lon, cc, a1, pop = c[1], c[2], c[3], float(c[4]), float(c[5]), c[8], c[10], int(c[14] or 0)
            jp = cc == 'JP'
            if not jp and (pop < 5000 or re.search(r'\d', name)):   # 「Paris 04 …」のような区は外す
                continue
            if jp and c[7] == 'PPLX' and pop < 50000:   # 町の中の一角（歌舞伎町など）は外す。東京の区は残る
                continue
            nm = ja_name(alts, jp) or name
            region = PREF.get(adm.get(f'{cc}.{a1}', ''), '') if jp else COUNTRY.get(cc, cc)
            rows.append(f'{round(lat * 1e4)}\t{round(lon * 1e4)}\t{nm}\t{region}\t{pop}')
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with gzip.open(OUT, 'wt', encoding='utf-8', compresslevel=9) as f:
        f.write('\n'.join(rows) + '\n')
    print(len(rows), '件', os.path.getsize(OUT) // 1024, 'KB →', OUT)


if __name__ == '__main__':
    main()
