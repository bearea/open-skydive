import Foundation
import OpenSkydiveCore

/// Derived from the names of one bundle only. MacAppCatalog resolves collisions
/// across the current installation, never the cache.
enum AppShortNames {
    private static let cache: NSCache<NSString, NSArray> = {
        let cache = NSCache<NSString, NSArray>()
        cache.countLimit = 4096
        return cache
    }()
    private static let words = try! NSRegularExpression(
        pattern: #"[A-Z]+(?=[A-Z][a-z]|[^a-zA-Z]|$)|[A-Z]?[a-z]+|[0-9]+|\p{Han}+"#
    )
    private static let vendors: Set<String> = ["apple", "google", "microsoft", "adobe"]
    // Exclude these from inference only. An installed QQ.app still owns "QQ".
    private static let excluded: Set<String> = [
        "dd", "ys", "wb", "qq",
        "app", "system", "local", "the", "open", "new",
        "file", "code", "visual", "audio", "image", "screen", "digital", "about", "appstore",
        "is", "it", "of", "on", "to", "go", "in", "as", "an", "at", "do", "or", "no", "ok", "my"
    ]
    private static let editions = ["桌面客户端", "桌面版", "客户端", "专业版", "国际版", "个人版", "企业版", "增强版", "极速版", "测试版", "正式版"]

    static func candidates(for raw: String, system: Bool = false) -> [String] {
        guard !raw.isEmpty, raw.count <= 200, !raw.contains("/"), !raw.contains(where: { $0.isNewline }) else { return [] }
        let cacheKey = (system ? "system:" + raw : "app:" + raw) as NSString
        if let cached = cache.object(forKey: cacheKey) as? [String] { return cached }
        var name = raw.precomposedStringWithCompatibilityMapping.trimmingCharacters(in: .whitespaces)
        if name.lowercased().hasSuffix(".app") { name.removeLast(4) }
        var result = Set<String>()
        if let suffix = editions.first(where: { name.hasSuffix($0) }), name.count >= suffix.count + 2 {
            name.removeLast(suffix.count)
            result.insert(name)
        }
        if (2...8).contains(name.count), name.unicodeScalars.allSatisfy({ $0.properties.isIdeographic }),
           let latin = name.applyingTransform(.toLatin, reverse: false)?.folding(options: .diacriticInsensitive, locale: nil) {
            let syllables = latin.lowercased().split(separator: " ")
            if syllables.count == name.count {
                result.insert(String(syllables.compactMap(\.first)))
            }
        }
        let parts = words.matches(in: name, range: NSRange(name.startIndex..., in: name)).compactMap { match in
            Range(match.range, in: name).map { String(name[$0]) }
        }
        if (2...7).contains(parts.count), let first = parts.first, let last = parts.last {
            // Keep a product name after a vendor prefix. Do not invent arbitrary
            // substrings from inside a word or abbreviate an unrelated filename.
            if vendors.contains(first.lowercased()), name.hasPrefix(first), last.count >= 3 {
                let product = parts.dropFirst()
                result.insert(product.joined())
                if product.count > 1 { result.insert(String(product.compactMap(\.first))) }
            }
            let boundary = name.dropFirst(first.count).first
            let acronym = first.count >= 2 && first.allSatisfy(\.isUppercase)
            let separated = boundary?.isWhitespace == true || boundary?.isPunctuation == true
            let distinctive = first.count >= 3 || first.unicodeScalars.first?.properties.isIdeographic == true
            if acronym || (!system && separated && distinctive && !first.allSatisfy(\.isNumber)) {
                result.insert(first)
            }
            if parts.allSatisfy({ $0.first?.isASCII == true && $0.first?.isLetter == true }) {
                let initials = parts.compactMap(\.first)
                result.insert(String(initials))
                if !system, parts.count >= 3, last.count >= 3 {
                    result.insert(String(initials.dropLast()) + last)
                }
            }
        }
        let key = MacAppCatalog.key(raw)
        let aliases = result.map(MacAppCatalog.key).filter {
            $0.count >= 2 && !excluded.contains($0) && !vendors.contains($0) && $0 != key && OpenTarget.folders[$0] == nil
        }
        cache.setObject(aliases as NSArray, forKey: cacheKey)
        return aliases
    }
}
