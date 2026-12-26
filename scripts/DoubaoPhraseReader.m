// Load only the disposable snapshot supplied by the Brain. Never open the live IME database.
#import <Foundation/Foundation.h>
#include <dlfcn.h>

@protocol PhraseReader <NSObject>
- (void)launchEngine:(NSInteger)mode sysDictPath:(NSString *)sys userDictPath:(NSString *)user;
- (void *)zhEngine;
- (NSArray *)getASRUserWords;
- (id)getASRGlobalContext:(int64_t)start endTimestamp:(int64_t)end;
@end

// Only annotate existing ASR words. Do not export timestamps, surrounding
// application text, or additional dictionary entries from the global context.
static NSDictionary *frequencies(id<PhraseReader> engine) {
    if (![engine respondsToSelector:@selector(getASRGlobalContext:endTimestamp:)]) return @{};
    @try {
        id context = [engine getASRGlobalContext:0 endTimestamp:(int64_t)(NSDate.date.timeIntervalSince1970 * 1000)];
        NSArray *items = [context valueForKeyPath:@"hotwords.userWords"];
        if (![items isKindOfClass:NSArray.class]) return @{};
        NSMutableDictionary *result = [NSMutableDictionary dictionary];
        for (id item in items) {
            NSString *word = [item valueForKey:@"word"];
            NSNumber *frequency = [item valueForKey:@"freq"];
            if ([word isKindOfClass:NSString.class] && [frequency isKindOfClass:NSNumber.class] &&
                frequency.integerValue > 0) result[word] = frequency;
        }
        return result;
    } @catch (NSException *exception) {
        return @{}; // Keep the ordinary word list on incompatible IME versions.
    }
}

int main(void) {
    @autoreleasepool {
        NSString *folder = [NSFileManager.defaultManager.currentDirectoryPath stringByAppendingString:@"/snapshot/"];
        if (![NSFileManager.defaultManager fileExistsAtPath:
                [folder stringByAppendingPathComponent:@"engine_storage.leveldb/CURRENT"]]) return 1;
        NSString *base = @"/Library/Input Methods/DoubaoIme.app/Contents/Frameworks/OimeEngine.framework/";
        NSString *library = [base stringByAppendingString:@"OimeEngine"];
        if (!dlopen(library.fileSystemRepresentation, RTLD_NOW | RTLD_LOCAL)) return 2;
        id<PhraseReader> engine = [NSClassFromString(@"ImeEngine") new];
        if (!engine) return 3;
        @try {
            [engine launchEngine:0
                     sysDictPath:[base stringByAppendingString:@"Resources/OimeEngineResources.bundle/"]
                    userDictPath:folder];
            if (![engine zhEngine]) return 4;
            NSArray *candidates = [engine getASRUserWords];
            if (![candidates isKindOfClass:NSArray.class]) return 5;
            NSDictionary *counts = frequencies(engine);
            NSMutableArray *words = [NSMutableArray array];
            for (NSDictionary *entry in candidates) {
                NSString *word = entry[@"word"], *kind = entry[@"class"];
                if (![word isKindOfClass:NSString.class] || ![kind isKindOfClass:NSString.class]) continue;
                NSMutableDictionary *hint = [@{@"word":word, @"class":kind} mutableCopy];
                if ([entry[@"frequency"] isKindOfClass:NSNumber.class]) hint[@"frequency"] = entry[@"frequency"];
                else if (counts[word]) hint[@"frequency"] = counts[word];
                [words addObject:hint];
            }
            NSData *json = [NSJSONSerialization dataWithJSONObject:words options:0 error:nil];
            if (!json || fwrite(json.bytes, 1, json.length, stdout) != json.length) return 8;
        } @catch (NSException *exception) {
            return 9;
        }
    }
    return 0;
}
