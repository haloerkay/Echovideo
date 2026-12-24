package com.orangecode.tianmu.agentbridge;

import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/** Title-only matching. Semantic guesses and account authorization are outside this matcher. */
public final class VideoTitleSearch {
    public static final int NO_MATCH = 0;
    public static final int LOOSE = 1;
    public static final int NORMALIZED = 2;
    public static final int LITERAL = 3;

    private static final String NUMERALS = "0-9零〇一二两三四五六七八九十百千万亿";
    private static final String EPISODE_UNITS = "集期话回章篇部季";
    private static final Pattern TERMS = Pattern.compile(
            "[a-z]+|[" + NUMERALS + "]+|[\\p{IsHan}&&[^" + NUMERALS + "]]+");
    private static final Pattern LATIN = Pattern.compile("[a-z]+");
    private static final Pattern NUMBER = Pattern.compile("[0-9]+");
    private static final Pattern CHINESE = Pattern.compile("\\p{IsHan}+");
    private static final Pattern MODEL_SUFFIX = Pattern.compile("[1-9][0-9]{0,4}[1-9]");
    private static final Pattern SEARCH_SHELL = Pattern.compile(
            "^(?:(?:帮我|给我|请|麻烦|这期|那期|我那条|测试|测|拍|讲|做)\\s*)+"
            + "|\\s*(?:的视频|视频|作品|那期|这期|那条)$");
    private static final Pattern MEASURED_ACTION = Pattern.compile(
            "^(\\p{IsHan}{1,12}[" + NUMERALS + "]{1,12}\\s*\\p{IsHan}{1,4}?)\\s*(?:测试|测|拍|讲|做)\\s*");
    private static final Set<String> FILLERS = Set.of("测","测试","拍","讲","做","视频","作品","那期","这期");
    private static final Map<String,String> ROMAN = Map.ofEntries(
            Map.entry("i","1"),Map.entry("ii","2"),Map.entry("iii","3"),Map.entry("iv","4"),
            Map.entry("v","5"),Map.entry("vi","6"),Map.entry("vii","7"),Map.entry("viii","8"),
            Map.entry("ix","9"),Map.entry("x","10"));
    private static final String CHINESE_DIGITS="零一二三四五六七八九";

    private final String literal;
    private final List<Term> query;
    private final List<String> anchors;

    public VideoTitleSearch(String query) {
        literal=query.strip().toLowerCase(Locale.ROOT);
        String stripped=SEARCH_SHELL.matcher(normalized(query)).replaceAll(" ").strip()
                .replaceAll("([a-z][0-9]+[一二两三四五六七八九0-9])代", "$1")
                .replaceAll("(?<=[0-9])\\s*[块元](?=\\s|[^0-9]|$)", " ");
        stripped=MEASURED_ACTION.matcher(stripped).replaceFirst("$1 ");
        this.query=terms(stripped).stream().filter(term->!FILLERS.contains(term.value())).toList();
        var english=this.query.stream().map(Term::value)
                .filter(word->word.length()>=3 && LATIN.matcher(word).matches()).distinct().toList();
        var chinese=this.query.stream().map(Term::value)
                .filter(word->CHINESE.matcher(word).matches() && word.length()>1).distinct().toList();
        anchors=english.isEmpty() && chinese.size()>1?chinese.stream().filter(word->word.length()>=3).toList():english;
    }

    public int rank(String title) {
        if(title.toLowerCase(Locale.ROOT).contains(literal))return LITERAL;
        return normalizedRank(title);
    }

    int normalizedRank(String title) {
        if(query.isEmpty())return NO_MATCH;
        String normalizedTitle=normalized(title);
        var tokens=terms(normalizedTitle);
        if(matchesInOrder(tokens))return NORMALIZED;
        if(unorderedCoverage(tokens))return NORMALIZED;
        if(query.size()==1 && CHINESE.matcher(query.get(0).value()).matches()){
            String han=query.get(0).value();
            if(han.length()>=4){
                for(int split=2;split<=han.length()-2;split++){
                    if(normalizedTitle.contains(han.substring(0,split)) && normalizedTitle.contains(han.substring(split)))
                        return NORMALIZED;
                }
            }
        }
        var keyTokens=this.query.stream().map(Term::value)
                .filter(w->LATIN.matcher(w).matches() || NUMBER.matcher(w).matches()).distinct().toList();
        boolean strongLatin=keyTokens.stream().anyMatch(w->w.length()>=3 && LATIN.matcher(w).matches());
        if(keyTokens.size()>=2 && strongLatin && matchesKeyTokensClose(tokens,keyTokens))return NORMALIZED;
        return tokens.stream().map(Term::value).anyMatch(token->anchors.contains(token)
                || CHINESE.matcher(token).matches() && anchors.stream().anyMatch(token::contains))?LOOSE:phoneticMatch(title)?LOOSE:NO_MATCH;
    }

    // Last-resort suggestions only. Match complete adjacent syllables, never a partial word.
    private static final class Romanizer {
        private static final com.ibm.icu.text.Transliterator PINYIN =
                com.ibm.icu.text.Transliterator.getInstance("Han-Latin; Latin-ASCII; Lower");
        static synchronized String convert(String text) { return PINYIN.transliterate(text); }
    }
    private boolean phoneticMatch(String title) {
        boolean latin = literal.matches("[a-z]{4,16}");
        if (!latin && !literal.matches("\\p{IsHan}{2,8}")) return false;
        String expected = latin ? literal : Romanizer.convert(literal).replace(" ", "");
        var words = CHINESE.matcher(title);
        while (words.find()) {
            var syllables = Romanizer.convert(words.group()).split(" +");
            for (int start = 0; start < syllables.length; start++) {
                var part = new StringBuilder();
                for (int end = start; end < syllables.length && part.length() < expected.length(); end++) {
                    part.append(syllables[end]);
                    if (end == start || part.length() != expected.length()) continue;
                    if (expected.contentEquals(part)) return true;
                    if (latin && expected.length() >= 5 && expected.substring(1).equals(part.substring(1))
                            && Set.of("dt","td","bp","pb","kg","gk").contains(expected.substring(0,1)+part.charAt(0)))
                        return true;
                }
            }
        }
        return false;
    }

    public int matchScore(String title) {
        if (query.isEmpty()) return 0;
        var tokens = terms(normalized(title));
        int score = 0;
        for (var term : query) {
            String value = term.value();
            boolean hit = tokens.stream().anyMatch(t -> t.value().equals(value)
                    || (CHINESE.matcher(value).matches() && value.length() >= 2 && t.value().contains(value)));
            if (hit) score += LATIN.matcher(value).matches() && value.length() >= 3 || NUMBER.matcher(value).matches() ? 2 : 1;
        }
        return score;
    }

    /** Word-order inversion still requires every number, episode pair and multi-character block. */
    private boolean unorderedCoverage(List<Term> title) {
        var blocks = new ArrayList<String>();
        var episodePairs = new ArrayList<EpisodePair>();
        for (int i = 0; i < query.size(); i++) {
            var term = query.get(i);
            String value = term.value();
            boolean number = NUMBER.matcher(value).matches();
            if (number && i + 1 < query.size()) {
                var next = query.get(i + 1);
                if (next.start() == term.end() && EPISODE_UNITS.indexOf(next.value().charAt(0)) >= 0) {
                    episodePairs.add(new EpisodePair(value, next.value().charAt(0)));
                    i++;
                    continue;
                }
            }
            if (number || value.length() >= 2) {
                if (CHINESE.matcher(value).matches() && value.length() > 4) {
                    for (int k = 0; k + 1 < value.length(); k += 2) {
                        blocks.add(value.substring(k, k + 2));
                    }
                } else {
                    blocks.add(value);
                }
            }
        }
        if (blocks.isEmpty() && episodePairs.isEmpty()) return false;
        if (episodePairs.isEmpty() && blocks.stream().allMatch(block -> NUMBER.matcher(block).matches())) return false;

        for (var episode : episodePairs) {
            boolean found = false;
            for (int i = 0; i + 1 < title.size(); i++) {
                if (title.get(i).value().equals(episode.number())
                        && title.get(i + 1).value().startsWith(String.valueOf(episode.unit()))) {
                    found = true;
                    break;
                }
            }
            if (!found) return false;
        }
        for (String block : blocks) {
            boolean chinese = CHINESE.matcher(block).matches();
            boolean found = title.stream().anyMatch(token -> token.value().equals(block)
                    || chinese && token.value().contains(block));
            if (!found) return false;
        }
        return true;
    }

    private static boolean matchesKeyTokensClose(List<Term> title, List<String> keys) {
        int prev = -1;
        for (String key : keys) {
            int found = -1;
            for (int i = prev + 1; i < title.size(); i++) {
                if (title.get(i).value().equals(key)) {
                    if (prev < 0 || i - prev - 1 <= 1) {
                        found = i;
                        break;
                    }
                }
            }
            if (found < 0) return false;
            prev = found;
        }
        return true;
    }

    private record Term(String value,int start,int end) {}
    private record EpisodePair(String number, char unit) {}
    private record Position(int token,int character) {}

    private static String normalized(String text) {
        return Normalizer.normalize(text,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
    }

    private static List<Term> terms(String text) {
        var result=new ArrayList<Term>();
        var matcher=TERMS.matcher(text);
        while(matcher.find()){
            String term=matcher.group();
            int start=matcher.start();
            int end=matcher.end();
            if(!result.isEmpty()){
                var prev=result.get(result.size()-1);
                if(prev.end()==start && NUMBER.matcher(prev.value()).matches()
                        && term.length()>1 && EPISODE_UNITS.indexOf(term.charAt(0))>=0){
                    result.add(new Term(term.substring(0,1),start,start+1));
                    term=term.substring(1);
                    start++;
                }
            }
            if(term.length()>1 && term.endsWith("第")){
                int split=end-1;
                result.add(new Term(term.substring(0,term.length()-1),start,split));
                result.add(new Term("第",split,end));
            } else {
                result.add(new Term(numberTerm(term),start,end));
            }
        }
        return result;
    }

    private static String numberTerm(String term) {
        if(ROMAN.containsKey(term))return ROMAN.get(term);
        if(NUMBER.matcher(term).matches() || !term.matches("[" + NUMERALS + "]+") || term.length()>12)return term;
        long total=0,section=0,digits=0;
        for(char character:term.replace('〇','零').replace('两','二').toCharArray()){
            int digit=character>='0' && character<='9'?character-'0':CHINESE_DIGITS.indexOf(character);
            if(digit>=0){digits=digits*10+digit;continue;}
            int unit=switch(character){case '十'->10;case '百'->100;case '千'->1000;case '万'->10000;case '亿'->100000000;default->0;};
            if(unit<10000){section+=(digits==0?1:digits)*unit;digits=0;}
            else {total+=(section+digits==0?1:section+digits)*unit;section=0;digits=0;}
        }
        return Long.toString(total+section+digits);
    }

    private boolean matchesInOrder(List<Term> title) {
        var position=new Position(0,0);
        for(int i=0;i<query.size();i++){
            var word=query.get(i);
            var next=i+1<query.size()?query.get(i+1):null;
            if(next!=null && word.end()==next.start() && LATIN.matcher(word.value()).matches()
                    && NUMBER.matcher(next.value()).matches()){
                position=findModel(title,position,word.value(),next.value());
                i++;
            } else position=findTerm(title,position,word.value());
            if(position==null)return false;
        }
        return true;
    }

    private static Position findModel(List<Term> title,Position at,String letters,String digits) {
        for(int i=at.token()+(at.character()>0?1:0);i+1<title.size();i++){
            if(!title.get(i).value().equals(letters))continue;
            String model=title.get(i+1).value();
            if(model.equals(digits))return new Position(i+2,0);
            if(!MODEL_SUFFIX.matcher(digits).matches() || !model.equals(digits.substring(0,digits.length()-1)))continue;
            int version=i+2;
            if(version<title.size() && Set.of("mark","mk").contains(title.get(version).value()))version++;
            if(version<title.size() && title.get(version).value().equals(digits.substring(digits.length()-1)))
                return new Position(version+1,0);
        }
        return null;
    }

    private static Position findTerm(List<Term> title,Position at,String word) {
        boolean chinese=CHINESE.matcher(word).matches();
        for(int i=at.token();i<title.size();i++){
            int offset=i==at.token()?at.character():0;
            String candidate=title.get(i).value();
            if(!chinese){
                if(offset==0 && word.equals(candidate))return new Position(i+1,0);
                continue;
            }
            int end=orderedEnd(candidate,word,offset);
            if(end>=0)return end==candidate.length()?new Position(i+1,0):new Position(i,end);
        }
        return null;
    }

    private static int orderedEnd(String candidate,String word,int offset) {
        for(int start=candidate.indexOf(word.charAt(0),offset);start>=0;start=candidate.indexOf(word.charAt(0),start+1)){
            int end=start+1;
            for(int i=1;i<word.length() && end>=0;i++){
                int next=candidate.indexOf(word.charAt(i),end);
                end=next>=end && next-end<=2?next+1:-1;
            }
            if(end>=0)return end;
        }
        return -1;
    }
}
