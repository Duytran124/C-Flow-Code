// Giải thích lỗi biên dịch g++ bằng tiếng Việt. Chạy hoàn toàn trên trình duyệt (không tốn CPU server).
(function () {
  const HEADERS = {
    cout: "iostream", cin: "iostream", cerr: "iostream", endl: "iostream",
    string: "string", getline: "string", to_string: "string", stoi: "string",
    vector: "vector", map: "map", set: "set", unordered_map: "unordered_map", unordered_set: "unordered_set",
    queue: "queue", stack: "stack", deque: "deque", priority_queue: "queue", pair: "utility", sort: "algorithm",
    reverse: "algorithm", max: "algorithm", min: "algorithm", swap: "algorithm", abs: "cmath", sqrt: "cmath", pow: "cmath",
    setw: "iomanip", setprecision: "iomanip", fixed: "iomanip", ifstream: "fstream", ofstream: "fstream",
    stringstream: "sstream", array: "array", bitset: "bitset", accumulate: "numeric", gcd: "numeric",
    memset: "cstring", strlen: "cstring", printf: "cstdio", scanf: "cstdio", rand: "cstdlib", srand: "cstdlib",
    uint32_t: "cstdint", int64_t: "cstdint", int32_t: "cstdint", uint64_t: "cstdint",
  };
  const STD_NAMES = new Set(["cout","cin","cerr","endl","string","vector","map","set","unordered_map","unordered_set","queue","stack","deque","priority_queue","pair","sort","reverse","max","min","swap","getline","to_string","stoi","setw","setprecision","fixed","array","bitset","ifstream","ofstream","stringstream","accumulate","gcd"]);
  const q = (s) => `<code>${s.replace(/[&<>]/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;"}[c]))}</code>`;
  const clean = (s) => s.replace(/[‘’]/g, "'");

  function prevCodeLine(lines, n) {
    for (let i = n - 2; i >= 0; i--) if ((lines[i] || "").trim() && !/^\s*(\/\/|#)/.test(lines[i])) return i + 1;
    return n;
  }

  // Mỗi luật: re khớp phần thông báo; make(m, ctx) trả {title, why, fix}.
  const RULES = [
    {re: /expected '(?:,' or ')?;' before '(.+?)'( token)?$/, make(m, c) {
      const first = c.lines[c.line - 1] || "";
      const atStart = c.col <= (first.length - first.trimStart().length) + 1;
      const at = atStart ? prevCodeLine(c.lines, c.line) : c.line;
      return {title: "Thiếu dấu chấm phẩy ;", line: at,
        why: `Trình biên dịch gặp ${q(m[1])} nhưng câu lệnh phía trước chưa kết thúc.`,
        fix: `Thêm ${q(";")} vào <b>cuối dòng ${at}</b>${atStart ? " (g++ báo ở dòng sau vì nó chỉ phát hiện khi đọc tới đó)" : ""}.`};
    }},
    {re: /expected '\}' at end of input/, make(m, c) {
      const o = (c.code.match(/\{/g) || []).length, cl = (c.code.match(/\}/g) || []).length;
      return {title: "Thiếu dấu đóng ngoặc nhọn }", line: c.line,
        why: `Code đang mở ${o} dấu ${q("{")} nhưng chỉ đóng ${cl} dấu ${q("}")}.`,
        fix: `Thêm ${q("}")} cho đủ cặp. Mẹo: thụt lề đều tay sẽ dễ thấy chỗ thiếu.`};
    }},
    {re: /expected declaration before '\}' token/, make: () => ({title: "Thừa dấu }", why: "Có một dấu đóng ngoặc nhọn không có dấu mở tương ứng.", fix: `Xoá bớt một dấu ${q("}")} hoặc kiểm tra xem có dấu ${q("{")} nào bị thiếu phía trên.`})},
    {re: /expected '\)' before (.+)/, make: (m) => ({title: "Thiếu dấu đóng ngoặc tròn )", why: `Có dấu ${q("(")} chưa được đóng trước ${q(clean(m[1]).replace(/ token$/, ""))}.`, fix: `Thêm ${q(")")} vào đúng chỗ; đếm lại số ${q("(")} và ${q(")")} ở dòng này.`})},
    {re: /'(.+?)' was not declared in this scope/, make(m, c) {
      const name = m[1], base = name.replace(/^std::/, "");
      const sug = (c.notes.match(/suggested alternative: '(.+?)'/) || [])[1];
      if (STD_NAMES.has(base) || HEADERS[base]) {
        const h = HEADERS[base];
        const inc = h ? ` và có ${q("#include <" + h + ">")}` : "";
        return {title: `Chưa khai báo ${name}`, why: `${q(base)} thuộc thư viện chuẩn nhưng chưa dùng được ở đây.`,
          fix: `Thêm ${q("using namespace std;")} (hoặc viết ${q("std::" + base)})${inc} ở đầu file.`};
      }
      const isCall = new RegExp("\\b" + name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\s*\\(").test(c.lines[c.line - 1] || "");
      if (isCall) return {title: `Hàm ${name} chưa được khai báo`, why: `Bạn gọi hàm ${q(name + "()")} nhưng nó chưa được viết (hoặc khai báo) trước dòng này, hoặc gõ sai tên.`,
        fix: sug ? `Có phải bạn định viết ${q(sug.replace(/^std::/, ""))}? Nếu không, hãy viết hàm ${q(name)} <b>phía trên</b> ${q("main")} (hoặc khai báo nguyên mẫu hàm trước).` : `Kiểm tra chính tả, hoặc viết hàm ${q(name)} <b>phía trên</b> ${q("main")} (hoặc khai báo nguyên mẫu hàm trước).`};
      return {title: `Biến/hàm ${name} chưa được khai báo`,
        why: `Tên ${q(name)} chưa được khai báo trước chỗ dùng. Thường do <b>gõ sai tên</b> (phân biệt hoa/thường), <b>quên khai báo biến</b>, hoặc biến khai báo trong <code>{ }</code> khác nên không dùng được ở đây.`,
        fix: sug ? `Có phải bạn định viết ${q(sug.replace(/^std::/, ""))}? Nếu không, hãy khai báo ${q(name)} trước khi dùng.` : `Kiểm tra chính tả, hoặc khai báo ${q(name)} (ví dụ ${q("int " + name + ";")}) trước dòng này.`};
    }},
    {re: /'(.+?)' does not name a type/, make: (m, c) => {
      const base = m[1].replace(/^std::/, "");
      return {title: `${m[1]} không phải là kiểu dữ liệu`, why: `g++ không biết ${q(m[1])} là kiểu gì.`,
        fix: HEADERS[base] ? `Thêm ${q("#include <" + HEADERS[base] + ">")} và ${q("using namespace std;")}.` : "Kiểm tra chính tả tên kiểu hoặc thiếu #include / khai báo class phía trên."};
    }},
    {re: /(?:fatal error: )?(.+?): No such file or directory/, make: (m) => ({title: `Không tìm thấy thư viện ${m[1]}`, why: `Dòng ${q("#include")} trỏ tới file không tồn tại.`, fix: `Kiểm tra chính tả (ví dụ ${q("iostream")}, ${q("vector")}). Thư viện chuẩn viết trong <code>&lt; &gt;</code>, file của bạn mới dùng <code>" "</code>.`})},
    {re: /invalid conversion from 'const char\*' to '(int|long|long long|double|float|char)'/, make: (m) => ({title: "Gán chữ cho biến số", why: `Bạn gán một chuỗi trong dấu ngoặc kép ${q('"..."')} cho biến kiểu ${q(m[1])}.`, fix: `Dùng ${q("string")} để chứa chữ, hoặc bỏ dấu nháy nếu muốn gán số. Ký tự đơn dùng ${q("'a'")} (nháy đơn).`})},
    {re: /conversion from '(.+?)' to non-scalar type 'std::(?:__cxx11::)?basic_string/, make: () => ({title: "Gán số cho string", why: `Không thể gán trực tiếp một số cho biến ${q("string")}.`, fix: `Dùng ${q("to_string(số)")} để đổi số thành chuỗi, hoặc gán chuỗi trong dấu ngoặc kép.`})},
    {re: /no match for 'operator(<<|>>)'/, make: (m) => ({title: `Dùng sai toán tử ${m[1]}`, why: m[1] === "<<" ? `${q("cin")} phải đi với ${q(">>")}, còn ${q("cout")} đi với ${q("<<")}. Hoặc kiểu dữ liệu này không in/đọc trực tiếp được.` : `${q("cout")} đi với ${q("<<")}, ${q("cin")} đi với ${q(">>")}. Hoặc kiểu dữ liệu này không đọc/in trực tiếp được (ví dụ cả vector).`, fix: `Kiểm tra: ${q("cin >> x;")} để nhập, ${q("cout << x;")} để in. Với vector/struct, hãy in từng phần tử.`})},
    {re: /no match for 'operator(.+?)' \(operand types are '(.+?)' and '(.+?)'\)/, make: (m) => ({title: `Không thể dùng toán tử ${m[1]} giữa 2 kiểu này`, why: `Toán tử ${q(m[1])} không áp dụng được cho ${q(m[2])} và ${q(m[3])}.`, fix: "Kiểm tra kiểu của 2 vế, đổi kiểu cho khớp hoặc dùng hàm phù hợp."})},
    {re: /no matching function for call to '(.+?)\('/, make: (m) => ({title: `Gọi hàm ${m[1]} sai tham số`, why: `Không có phiên bản nào của ${q(m[1])} khớp với <b>số lượng hoặc kiểu</b> đối số bạn truyền vào.`, fix: "Xem lại khai báo hàm: truyền đủ số đối số, đúng thứ tự và đúng kiểu."})},
    {re: /too (many|few) arguments to function/, make: (m) => ({title: m[1] === "many" ? "Truyền thừa đối số cho hàm" : "Truyền thiếu đối số cho hàm", why: "Số đối số khi gọi hàm không bằng số tham số khi khai báo.", fix: "So lại dòng gọi hàm với phần khai báo hàm."})},
    {re: /redefinition of '(.+?)'|'(.+?)' redeclared/, make: (m) => ({title: `Khai báo trùng ${m[1] || m[2]}`, why: `Tên ${q(m[1] || m[2])} đã được khai báo ở phía trên trong cùng phạm vi.`, fix: "Đổi tên một trong hai, hoặc bỏ khai báo thừa."})},
    {re: /a function-definition is not allowed here/, make: () => ({title: "Định nghĩa hàm bên trong hàm khác", why: "Thường do thiếu dấu } ở hàm phía trên nên g++ tưởng hàm mới nằm trong hàm cũ.", fix: `Kiểm tra lại các cặp ${q("{ }")} của hàm phía trên dòng này.`})},
    {re: /'main' must return 'int'/, make: () => ({title: "main phải trả về int", why: `Hàm ${q("main")} cần có kiểu trả về ${q("int")}.`, fix: `Viết ${q("int main()")} thay vì ${q("void main()")}.`})},
    {re: /stray '(.+?)' in program/, make: () => ({title: "Có ký tự lạ trong code", why: `Thường do copy code từ Word/Zalo/web nên dính dấu nháy cong ${q("“ ”")} hoặc khoảng trắng đặc biệt.`, fix: "Xoá và gõ lại ký tự đó bằng bàn phím (dấu nháy thẳng " + q('"') + ")."})},
    {re: /missing terminating (.) character/, make: (m) => ({title: "Thiếu dấu nháy đóng", why: `Chuỗi hoặc ký tự bắt đầu bằng ${q(m[1])} nhưng không có ${q(m[1])} kết thúc trên cùng dòng.`, fix: `Thêm ${q(m[1])} ở cuối chuỗi.`})},
    {re: /lvalue required as left operand of assignment/, make: () => ({title: "Vế trái của dấu = không gán được", why: `Bạn đang gán giá trị cho một thứ không phải biến (ví dụ ${q("5 = x")} hoặc ${q("a + b = c")}).`, fix: `Nếu muốn so sánh, dùng ${q("==")}. Nếu muốn gán, vế trái phải là một biến.`})},
    {re: /assignment of read-only (?:variable|location) '(.+?)'/, make: (m) => ({title: `Không thể sửa ${m[1]}`, why: `${q(m[1])} được khai báo ${q("const")} nên không được thay đổi.`, fix: `Bỏ ${q("const")} nếu cần sửa giá trị.`})},
    {re: /invalid types '(.+?)\[(.+?)\]' for array subscript/, make: () => ({title: "Dùng [ ] với thứ không phải mảng", why: `Dấu ${q("[ ]")} chỉ dùng cho mảng, vector, string, map...`, fix: "Kiểm tra lại kiểu của biến phía trước dấu [ ]."})},
    {re: /jump to case label/, make: () => ({title: "Khai báo biến trong case", why: `Trong ${q("switch")}, không được khai báo biến ngay dưới một ${q("case")} mà không có ngoặc.`, fix: `Bọc nội dung case trong ${q("{ ... }")}.`})},
    {re: /expected primary-expression before '(.+?)'( token)?/, make: (m) => ({title: "Biểu thức bị thiếu hoặc sai cú pháp", why: `g++ gặp ${q(m[1])} ở chỗ đáng ra phải là một giá trị/biến. Thường là <b>hệ quả của lỗi phía trước</b> (thiếu ${q(";")}, ${q(")")} hoặc tên bị khai báo sai).`, fix: "Sửa lỗi đầu tiên trước rồi biên dịch lại, lỗi này thường tự biến mất."})},
    {re: /expected unqualified-id before '(.+?)'/, make: (m) => ({title: "Cú pháp sai ở ngoài hàm", why: `g++ không hiểu ${q(m[1])} ở vị trí này.`, fix: `Kiểm tra xem có thừa/thiếu ${q("}")} hoặc ${q(";")} ở phía trên.`})},
    {re: /undefined reference to `?(.+?)'?$/, make: (m) => ({title: `Không tìm thấy phần định nghĩa của ${m[1].replace(/\(.*$/, "")}`, why: m[1].startsWith("main") ? `Chương trình không có hàm ${q("main")}.` : `Hàm ${q(m[1])} được khai báo/gọi nhưng chưa được viết thân hàm.`, fix: "Viết thân hàm đầy đủ, hoặc kiểm tra chính tả tên hàm."})},
    {re: /ISO C\+\+ forbids declaration of '(.+?)' with no type/, make: (m) => ({title: `Thiếu kiểu cho ${m[1]}`, why: `${q(m[1])} được khai báo mà không ghi kiểu dữ liệu.`, fix: `Thêm kiểu, ví dụ ${q("int " + m[1] + ";")}.`})},
    {re: /'(.+?)' has not been declared/, make: (m) => ({title: `${m[1]} chưa được khai báo`, why: `Tên ${q(m[1])} chưa tồn tại ở chỗ này (thường là tham số hàm hoặc thành viên của class).`, fix: "Kiểm tra chính tả và khai báo phía trên."})},
    {re: /call of overloaded '(.+?)' is ambiguous/, make: (m) => ({title: "Gọi hàm bị mơ hồ", why: `Có nhiều hàm cùng tên ${q(m[1])} và g++ không biết chọn cái nào (ví dụ truyền ${q("int")} vào hàm nhận ${q("double")} và ${q("float")}).`, fix: `Ép kiểu rõ ràng, ví dụ ${q("(double)x")}.`})},
  ];

  function explain(stderr, code) {
    const lines = code.split("\n");
    const out = [], seen = new Set();
    const blocks = stderr.split(/\n(?=\S+?:\d+:\d+: )/);
    for (const raw of blocks) {
      const h = raw.match(/^\S+?:(\d+):(\d+): (?:fatal )?error: (.*)$/m);
      let msg, line, col;
      if (h) { line = +h[1]; col = +h[2]; msg = clean(h[3]); }
      else {
        const l = raw.match(/undefined reference to .*$/m);
        if (!l) continue;
        msg = clean(l[0]); line = 0; col = 0;
      }
      for (const r of RULES) {
        const m = msg.match(r.re);
        if (!m) continue;
        const e = r.make(m, {lines, line, col, code, notes: clean(raw)});
        e.line = e.line || line;
        const key = e.title + "@" + e.line;
        if (!seen.has(key)) { seen.add(key); e.src = (lines[e.line - 1] || "").trim(); out.push(e); }
        break;
      }
      if (out.length >= 4) break;
    }
    return out;
  }

  window.cppflowExplainCompile = explain;
})();
