// v62: thư viện bài mẫu (mỗi bài đã biên dịch và chạy thử). Thêm bài mới: thêm 1 phần tử vào mảng này.
window.CF_SAMPLES = [
 {
  "id": "tong-hai-so",
  "topic": "Cơ bản",
  "title": "Tổng hai số",
  "desc": "Đọc 2 số nguyên và in tổng. Dùng Debug để xem a, b, sum thay đổi.",
  "input": "3 4",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int a, b;\n    cin >> a >> b;\n    int sum = a + b;\n    cout << sum;\n    return 0;\n}\n"
 },
 {
  "id": "chan-le",
  "topic": "Cơ bản",
  "title": "Chẵn hay lẻ",
  "desc": "Rẽ nhánh if / else.",
  "input": "7",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    if (n % 2 == 0)\n        cout << \"chan\";\n    else\n        cout << \"le\";\n    return 0;\n}\n"
 },
 {
  "id": "tong-1-den-n",
  "topic": "Cơ bản",
  "title": "Tổng từ 1 đến n",
  "desc": "Vòng lặp for cộng dồn.",
  "input": "5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n, sum = 0;\n    cin >> n;\n    for (int i = 1; i <= n; i++)\n        sum += i;\n    cout << sum;\n    return 0;\n}\n"
 },
 {
  "id": "so-nguyen-to",
  "topic": "Cơ bản",
  "title": "Kiểm tra số nguyên tố",
  "desc": "Thử chia từ 2 đến căn n.",
  "input": "29",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    bool prime = n >= 2;\n    for (int i = 2; i * i <= n; i++)\n    {\n        if (n % i == 0)\n        {\n            prime = false;\n            break;\n        }\n    }\n    cout << (prime ? \"nguyen to\" : \"khong\");\n    return 0;\n}\n"
 },
 {
  "id": "ucln",
  "topic": "Cơ bản",
  "title": "Ước chung lớn nhất (Euclid)",
  "desc": "Vòng while: (a, b) -> (b, a % b).",
  "input": "48 18",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int a, b;\n    cin >> a >> b;\n    while (b != 0)\n    {\n        int r = a % b;\n        a = b;\n        b = r;\n    }\n    cout << a;\n    return 0;\n}\n"
 },
 {
  "id": "dao-nguoc-mang",
  "topic": "Mảng",
  "title": "Đảo ngược mảng",
  "desc": "Hoán đổi hai đầu mảng (hai con trỏ i, j).",
  "input": "5\n1 2 3 4 5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    for (int i = 0, j = n - 1; i < j; i++, j--)\n        swap(a[i], a[j]);\n    for (int i = 0; i < n; i++)\n        cout << a[i] << \" \";\n    return 0;\n}\n"
 },
 {
  "id": "max-mang",
  "topic": "Mảng",
  "title": "Tìm phần tử lớn nhất",
  "desc": "Duyệt mảng và giữ giá trị lớn nhất.",
  "input": "6\n3 9 2 7 9 1",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    int best = a[0];\n    for (int i = 1; i < n; i++)\n        if (a[i] > best)\n            best = a[i];\n    cout << best;\n    return 0;\n}\n"
 },
 {
  "id": "tong-tien-to",
  "topic": "Mảng",
  "title": "Tổng tiền tố (prefix sum)",
  "desc": "pre[i] = tổng a[1..i]; tổng đoạn l..r = pre[r] - pre[l-1].",
  "input": "5\n2 4 6 8 10\n2 4",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100], pre[100] = {};\n    for (int i = 1; i <= n; i++)\n    {\n        cin >> a[i];\n        pre[i] = pre[i - 1] + a[i];\n    }\n    int l, r;\n    cin >> l >> r;\n    cout << pre[r] - pre[l - 1];\n    return 0;\n}\n"
 },
 {
  "id": "sap-xep-noi-bot",
  "topic": "Sắp xếp",
  "title": "Sắp xếp nổi bọt",
  "desc": "Hai vòng for, so sánh và đổi chỗ hai phần tử kề nhau.",
  "input": "6\n5 2 9 1 5 6",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    for (int i = 0; i < n - 1; i++)\n        for (int j = 0; j < n - 1 - i; j++)\n            if (a[j] > a[j + 1])\n                swap(a[j], a[j + 1]);\n    for (int i = 0; i < n; i++)\n        cout << a[i] << \" \";\n    return 0;\n}\n"
 },
 {
  "id": "sap-xep-chon",
  "topic": "Sắp xếp",
  "title": "Sắp xếp chọn",
  "desc": "Mỗi lượt chọn phần tử nhỏ nhất đưa về đầu.",
  "input": "6\n5 2 9 1 5 6",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    for (int i = 0; i < n - 1; i++)\n    {\n        int m = i;\n        for (int j = i + 1; j < n; j++)\n            if (a[j] < a[m])\n                m = j;\n        swap(a[i], a[m]);\n    }\n    for (int i = 0; i < n; i++)\n        cout << a[i] << \" \";\n    return 0;\n}\n"
 },
 {
  "id": "tim-nhi-phan",
  "topic": "Sắp xếp",
  "title": "Tìm kiếm nhị phân",
  "desc": "Mảng đã sắp xếp, mỗi lần bỏ một nửa.",
  "input": "7\n1 3 5 7 9 11 13\n9",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[100];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    int x;\n    cin >> x;\n    int lo = 0, hi = n - 1, pos = -1;\n    while (lo <= hi)\n    {\n        int mid = (lo + hi) / 2;\n        if (a[mid] == x)\n        {\n            pos = mid;\n            break;\n        }\n        if (a[mid] < x)\n            lo = mid + 1;\n        else\n            hi = mid - 1;\n    }\n    cout << pos;\n    return 0;\n}\n"
 },
 {
  "id": "tong-ma-tran",
  "topic": "Mảng 2 chiều",
  "title": "Tổng các hàng của ma trận",
  "desc": "Mảng 2 chiều a[i][j], cộng theo từng hàng.",
  "input": "3 4\n1 2 3 4\n5 6 7 8\n9 10 11 12",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint a[105][105];\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    for (int i = 1; i <= n; i++)\n        for (int j = 1; j <= m; j++)\n            cin >> a[i][j];\n    for (int i = 1; i <= n; i++)\n    {\n        int sum = 0;\n        for (int j = 1; j <= m; j++)\n            sum += a[i][j];\n        cout << sum << \"\\n\";\n    }\n    return 0;\n}\n"
 },
 {
  "id": "loang-bfs",
  "topic": "Mảng 2 chiều",
  "title": "Loang BFS: vùng lớn nhất",
  "desc": "Các ô 1 liền kề (4 hướng) là một vùng; in tổng lớn nhất. Xem lưới vàng/xanh khi loang.",
  "input": "4 5\n1 1 0 0 1\n0 1 0 1 1\n1 0 0 0 0\n1 1 0 1 0",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\n#define pii pair<int, int>\n\nint a[1005][1005];\nbool visited[1005][1005];\nint Vx[4] = { -1, 0, 1, 0 };\nint Vy[4] = { 0, 1, 0, -1 };\n\nint n, m, sum = 0;\n\nvoid bfs(int i, int j)\n{\n    queue<pii> q;\n\n    visited[i][j] = true;\n    q.push({i, j});\n\n    while (!q.empty())\n    {\n        auto [x, y] = q.front(); q.pop();\n\n        sum += a[x][y];\n\n        for (int k = 0; k <= 3; k++)\n        {\n            int xx = Vx[k] + x;\n            int yy = Vy[k] + y;\n\n            if (xx < 1 || xx > n || yy < 1 || yy > m || visited[xx][yy] || a[xx][yy] == 0) continue;\n\n            visited[xx][yy] = true;\n            q.push({xx, yy});\n        }\n    }\n}\n\nint main()\n{\n    cin >> n >> m;\n\n    for (int i = 1; i <= n; i++)\n        for (int j = 1; j <= m; j++)\n            cin >> a[i][j];\n\n    int res = 0;\n    for (int i = 1; i <= n; i++)\n    {\n        for (int j = 1; j <= m; j++)\n        {\n            if (a[i][j] != 0 && !visited[i][j])\n            {\n                sum = 0;\n                bfs(i, j);\n                res = max(res, sum);\n            }\n        }\n    }\n\n    cout << res;\n    return 0;\n}\n"
 },
 {
  "id": "dem-dao-dfs",
  "topic": "Mảng 2 chiều",
  "title": "Đếm số đảo (DFS)",
  "desc": "Mỗi lần gặp ô 1 chưa thăm thì loang DFS và tăng số đảo.",
  "input": "4 5\n1 1 0 0 1\n0 1 0 1 1\n1 0 0 0 0\n1 1 0 1 0",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint a[105][105];\nbool visited[105][105];\nint n, m;\n\nvoid dfs(int x, int y)\n{\n    if (x < 1 || x > n || y < 1 || y > m || visited[x][y] || a[x][y] == 0)\n        return;\n    visited[x][y] = true;\n    dfs(x - 1, y);\n    dfs(x + 1, y);\n    dfs(x, y - 1);\n    dfs(x, y + 1);\n}\n\nint main()\n{\n    cin >> n >> m;\n    for (int i = 1; i <= n; i++)\n        for (int j = 1; j <= m; j++)\n            cin >> a[i][j];\n    int count = 0;\n    for (int i = 1; i <= n; i++)\n        for (int j = 1; j <= m; j++)\n            if (a[i][j] == 1 && !visited[i][j])\n            {\n                count++;\n                dfs(i, j);\n            }\n    cout << count;\n    return 0;\n}\n"
 },
 {
  "id": "duong-di-me-cung",
  "topic": "Mảng 2 chiều",
  "title": "Đường ngắn nhất trong mê cung",
  "desc": "BFS tính số bước từ (1,1) đến (n,m); ô 0 là tường.",
  "input": "4 4\n1 1 0 1\n0 1 1 1\n1 0 0 1\n1 1 1 1",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint a[55][55], d[55][55];\nint n, m;\nint dx[4] = {-1, 0, 1, 0}, dy[4] = {0, 1, 0, -1};\n\nint main()\n{\n    cin >> n >> m;\n    for (int i = 1; i <= n; i++)\n        for (int j = 1; j <= m; j++)\n            cin >> a[i][j];\n    queue<pair<int, int>> q;\n    d[1][1] = 1;\n    q.push({1, 1});\n    while (!q.empty())\n    {\n        auto [x, y] = q.front();\n        q.pop();\n        for (int k = 0; k < 4; k++)\n        {\n            int xx = x + dx[k], yy = y + dy[k];\n            if (xx < 1 || xx > n || yy < 1 || yy > m || a[xx][yy] == 0 || d[xx][yy] != 0)\n                continue;\n            d[xx][yy] = d[x][y] + 1;\n            q.push({xx, yy});\n        }\n    }\n    cout << d[n][m] - 1;\n    return 0;\n}\n"
 },
 {
  "id": "giai-thua",
  "topic": "Đệ quy",
  "title": "Giai thừa",
  "desc": "Hàm tự gọi chính nó. Bấm Vào hàm để xem cây gọi hàm.",
  "input": "5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint giaiThua(int n)\n{\n    if (n <= 1)\n        return 1;\n    return n * giaiThua(n - 1);\n}\n\nint main()\n{\n    int n;\n    cin >> n;\n    cout << giaiThua(n);\n    return 0;\n}\n"
 },
 {
  "id": "fibonacci-de-quy",
  "topic": "Đệ quy",
  "title": "Fibonacci đệ quy",
  "desc": "Mỗi lời gọi sinh hai lời gọi con; cây gọi hàm rất dễ nhìn.",
  "input": "5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint fib(int n)\n{\n    if (n <= 1)\n        return n;\n    return fib(n - 1) + fib(n - 2);\n}\n\nint main()\n{\n    int n;\n    cin >> n;\n    cout << fib(n);\n    return 0;\n}\n"
 },
 {
  "id": "thap-ha-noi",
  "topic": "Đệ quy",
  "title": "Tháp Hà Nội",
  "desc": "Chuyển n đĩa từ cột A sang C qua B.",
  "input": "3",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nvoid hanoi(int n, char from, char to, char via)\n{\n    if (n == 0)\n        return;\n    hanoi(n - 1, from, via, to);\n    cout << from << \" -> \" << to << \"\\n\";\n    hanoi(n - 1, via, to, from);\n}\n\nint main()\n{\n    int n;\n    cin >> n;\n    hanoi(n, 'A', 'C', 'B');\n    return 0;\n}\n"
 },
 {
  "id": "hoan-vi",
  "topic": "Đệ quy",
  "title": "Liệt kê hoán vị",
  "desc": "Quay lui: thử từng số chưa dùng ở mỗi vị trí.",
  "input": "3",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint n;\nint a[10];\nbool used[10];\n\nvoid gen(int pos)\n{\n    if (pos > n)\n    {\n        for (int i = 1; i <= n; i++)\n            cout << a[i] << \" \";\n        cout << \"\\n\";\n        return;\n    }\n    for (int v = 1; v <= n; v++)\n    {\n        if (used[v])\n            continue;\n        used[v] = true;\n        a[pos] = v;\n        gen(pos + 1);\n        used[v] = false;\n    }\n}\n\nint main()\n{\n    cin >> n;\n    gen(1);\n    return 0;\n}\n"
 },
 {
  "id": "stack-ngoac",
  "topic": "Cấu trúc dữ liệu",
  "title": "Kiểm tra ngoặc hợp lệ (stack)",
  "desc": "Gặp ( thì push, gặp ) thì pop.",
  "input": "(()())",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    string s;\n    cin >> s;\n    stack<char> st;\n    bool ok = true;\n    for (char c : s)\n    {\n        if (c == '(')\n            st.push(c);\n        else\n        {\n            if (st.empty())\n            {\n                ok = false;\n                break;\n            }\n            st.pop();\n        }\n    }\n    if (!st.empty())\n        ok = false;\n    cout << (ok ? \"hop le\" : \"sai\");\n    return 0;\n}\n"
 },
 {
  "id": "queue-mo-phong",
  "topic": "Cấu trúc dữ liệu",
  "title": "Hàng đợi (queue)",
  "desc": "push vào cuối, pop từ đầu (vào trước ra trước).",
  "input": "5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    queue<int> q;\n    for (int i = 1; i <= n; i++)\n        q.push(i * i);\n    while (!q.empty())\n    {\n        cout << q.front() << \" \";\n        q.pop();\n    }\n    return 0;\n}\n"
 },
 {
  "id": "bfs-do-thi",
  "topic": "Đồ thị",
  "title": "BFS trên đồ thị",
  "desc": "In thứ tự thăm các đỉnh bắt đầu từ đỉnh 1.",
  "input": "6 6\n1 2\n1 3\n2 4\n3 4\n4 5\n5 6",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nvector<int> adj[105];\nbool visited[105];\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    for (int i = 0; i < m; i++)\n    {\n        int u, v;\n        cin >> u >> v;\n        adj[u].push_back(v);\n        adj[v].push_back(u);\n    }\n    queue<int> q;\n    q.push(1);\n    visited[1] = true;\n    while (!q.empty())\n    {\n        int u = q.front();\n        q.pop();\n        cout << u << \" \";\n        for (int v : adj[u])\n            if (!visited[v])\n            {\n                visited[v] = true;\n                q.push(v);\n            }\n    }\n    return 0;\n}\n"
 },
 {
  "id": "dfs-do-thi",
  "topic": "Đồ thị",
  "title": "DFS trên đồ thị",
  "desc": "Đi sâu hết mức rồi quay lại.",
  "input": "6 6\n1 2\n1 3\n2 4\n3 4\n4 5\n5 6",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nvector<int> adj[105];\nbool visited[105];\n\nvoid dfs(int u)\n{\n    visited[u] = true;\n    cout << u << \" \";\n    for (int v : adj[u])\n        if (!visited[v])\n            dfs(v);\n}\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    for (int i = 0; i < m; i++)\n    {\n        int u, v;\n        cin >> u >> v;\n        adj[u].push_back(v);\n        adj[v].push_back(u);\n    }\n    dfs(1);\n    return 0;\n}\n"
 },
 {
  "id": "dijkstra",
  "topic": "Đồ thị",
  "title": "Dijkstra: đường đi ngắn nhất",
  "desc": "Trọng số không âm. Mỗi lần lấy đỉnh gần nhất trong priority_queue rồi cập nhật hàng xóm. In khoảng cách từ đỉnh 1.",
  "input": "5 6\n1 2 4\n1 3 1\n3 2 2\n2 4 1\n3 4 5\n4 5 3",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    vector<pair<int, int>> adj[105];\n    for (int i = 0; i < m; i++)\n    {\n        int u, v, w;\n        cin >> u >> v >> w;\n        adj[u].push_back({v, w});\n        adj[v].push_back({u, w});\n    }\n    int dist[105];\n    for (int i = 1; i <= n; i++)\n        dist[i] = 1000000000;\n    dist[1] = 0;\n    priority_queue<pair<int, int>, vector<pair<int, int>>, greater<pair<int, int>>> pq;\n    pq.push({0, 1});\n    while (!pq.empty())\n    {\n        auto [d, u] = pq.top();\n        pq.pop();\n        if (d > dist[u])\n            continue;\n        for (auto [v, w] : adj[u])\n        {\n            if (dist[u] + w < dist[v])\n            {\n                dist[v] = dist[u] + w;\n                pq.push({dist[v], v});\n            }\n        }\n    }\n    for (int i = 1; i <= n; i++)\n        cout << dist[i] << \" \";\n    return 0;\n}\n"
 },
 {
  "id": "kruskal",
  "topic": "Đồ thị",
  "title": "Kruskal: cây khung nhỏ nhất",
  "desc": "Sắp xếp cạnh theo trọng số, dùng DSU để bỏ cạnh tạo chu trình.",
  "input": "4 5\n1 2 1\n2 3 3\n1 3 2\n3 4 4\n2 4 5",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nstruct Edge\n{\n    int u, v, w;\n};\n\nint parent_[105];\n\nint findRoot(int x)\n{\n    while (parent_[x] != x)\n    {\n        parent_[x] = parent_[parent_[x]];\n        x = parent_[x];\n    }\n    return x;\n}\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    vector<Edge> edges(m);\n    for (int i = 0; i < m; i++)\n        cin >> edges[i].u >> edges[i].v >> edges[i].w;\n    sort(edges.begin(), edges.end(), [](const Edge &a, const Edge &b) { return a.w < b.w; });\n    for (int i = 1; i <= n; i++)\n        parent_[i] = i;\n    int total = 0;\n    for (int i = 0; i < m; i++)\n    {\n        int ru = findRoot(edges[i].u);\n        int rv = findRoot(edges[i].v);\n        if (ru != rv)\n        {\n            parent_[ru] = rv;\n            total += edges[i].w;\n        }\n    }\n    cout << total;\n    return 0;\n}\n"
 },
 {
  "id": "kosaraju",
  "topic": "Đồ thị",
  "title": "Kosaraju: thành phần liên thông mạnh",
  "desc": "DFS lần 1 ghi thứ tự kết thúc, DFS lần 2 trên đồ thị đảo cạnh.",
  "input": "5 6\n1 2\n2 3\n3 1\n3 4\n4 5\n5 4",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nvector<int> adj[105], radj[105];\nbool visited[105];\nint comp[105];\nstack<int> order;\n\nvoid dfs1(int u)\n{\n    visited[u] = true;\n    for (int v : adj[u])\n        if (!visited[v])\n            dfs1(v);\n    order.push(u);\n}\n\nvoid dfs2(int u, int id)\n{\n    comp[u] = id;\n    for (int v : radj[u])\n        if (comp[v] == 0)\n            dfs2(v, id);\n}\n\nint main()\n{\n    int n, m;\n    cin >> n >> m;\n    for (int i = 0; i < m; i++)\n    {\n        int u, v;\n        cin >> u >> v;\n        adj[u].push_back(v);\n        radj[v].push_back(u);\n    }\n    for (int i = 1; i <= n; i++)\n        if (!visited[i])\n            dfs1(i);\n    int count = 0;\n    while (!order.empty())\n    {\n        int u = order.top();\n        order.pop();\n        if (comp[u] == 0)\n        {\n            count++;\n            dfs2(u, count);\n        }\n    }\n    cout << count << \"\\n\";\n    for (int i = 1; i <= n; i++)\n        cout << comp[i] << \" \";\n    return 0;\n}\n"
 },
 {
  "id": "fibonacci-dp",
  "topic": "Quy hoạch động",
  "title": "Fibonacci bằng quy hoạch động",
  "desc": "Lưu kết quả vào mảng, mỗi số chỉ tính một lần.",
  "input": "10",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    long long f[100];\n    f[0] = 0;\n    f[1] = 1;\n    for (int i = 2; i <= n; i++)\n        f[i] = f[i - 1] + f[i - 2];\n    cout << f[n];\n    return 0;\n}\n"
 },
 {
  "id": "cai-tui",
  "topic": "Quy hoạch động",
  "title": "Bài cái túi 0/1",
  "desc": "dp[w] = giá trị lớn nhất với sức chứa w.",
  "input": "4 7\n1 1\n3 4\n4 5\n5 7",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n, W;\n    cin >> n >> W;\n    int dp[105] = {};\n    for (int i = 0; i < n; i++)\n    {\n        int w, v;\n        cin >> w >> v;\n        for (int c = W; c >= w; c--)\n            dp[c] = max(dp[c], dp[c - w] + v);\n    }\n    cout << dp[W];\n    return 0;\n}\n"
 },
 {
  "id": "lis",
  "topic": "Quy hoạch động",
  "title": "Dãy con tăng dài nhất",
  "desc": "dp[i] = độ dài dãy tăng dài nhất kết thúc tại i.",
  "input": "8\n10 9 2 5 3 7 101 18",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    int n;\n    cin >> n;\n    int a[105], dp[105];\n    for (int i = 0; i < n; i++)\n        cin >> a[i];\n    int best = 0;\n    for (int i = 0; i < n; i++)\n    {\n        dp[i] = 1;\n        for (int j = 0; j < i; j++)\n            if (a[j] < a[i])\n                dp[i] = max(dp[i], dp[j] + 1);\n        best = max(best, dp[i]);\n    }\n    cout << best;\n    return 0;\n}\n"
 },
 {
  "id": "palindrome",
  "topic": "Xâu ký tự",
  "title": "Xâu đối xứng",
  "desc": "So sánh ký tự đầu với cuối.",
  "input": "level",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    string s;\n    cin >> s;\n    bool ok = true;\n    for (int i = 0, j = (int)s.size() - 1; i < j; i++, j--)\n        if (s[i] != s[j])\n            ok = false;\n    cout << (ok ? \"doi xung\" : \"khong\");\n    return 0;\n}\n"
 },
 {
  "id": "dem-ky-tu",
  "topic": "Xâu ký tự",
  "title": "Đếm tần suất chữ cái",
  "desc": "Mảng đếm cnt[c - 'a'].",
  "input": "banana",
  "code": "#include <bits/stdc++.h>\nusing namespace std;\n\nint main()\n{\n    string s;\n    cin >> s;\n    int cnt[26] = {};\n    for (char c : s)\n        cnt[c - 'a']++;\n    for (int i = 0; i < 26; i++)\n        if (cnt[i] > 0)\n            cout << char('a' + i) << \": \" << cnt[i] << \"\\n\";\n    return 0;\n}\n"
 }
];
